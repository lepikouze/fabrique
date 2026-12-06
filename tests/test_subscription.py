"""Claude subscription provider: the token from `claude setup-token` goes to the unmodified Claude Code program of a job,
and nowhere else. The dashboard never calls a model with it, the key gateway never relays it, and its usage is not counted
in dollars. The agent's commands can read it (no bubblewrap sandbox in a hardened container): jobs are refused until the
admin accepts that on the provider."""
import json
import httpx
import pytest
from app import challenge, db, providers, translate
from runner import agent as ragent
from runner import gateway, review
from runner import main as rmain

TOKEN = "sk-ant-oat01-jeton-de-test"


def no_network(req):
    raise AssertionError(f"no call may be made with a subscription token: {req.url}")


@pytest.fixture
def sub(monkeypatch):
    monkeypatch.setattr(providers, "TRANSPORT", httpx.MockTransport(no_network))
    with db.tx() as c:
        pid = providers.save(c, "alice", "claude-subscription", "subscription", "Abonnement", "http://ailleurs.test", TOKEN,
                             token_visible=True)
        models = providers.fetch_models(c, pid)
        providers.enable(c, "alice", pid, models)
    return pid


def test_provider_has_fixed_address_and_claude_code_aliases_without_any_call(sub):
    with db.tx() as c:
        p = next(x for x in providers.listing(c) if x["id"] == sub)
        assert p["base_url"] == "https://api.anthropic.com" and p["has_key"]          # the address entered is ignored
        assert providers.fetch_models(c, sub) == [{"id": i, "name": n} for i, n in providers.SUBSCRIPTION_MODELS]
        assert providers.probe(c, sub, "opus") == {"anthropic": True, "openai": False}
        m = next(x for x in providers.models_with_provider(c) if x["id"] == "sonnet")
        assert m["apis"] == ["anthropic"] and providers.compatible(m, "claude-code") and not providers.compatible(m, "codex")


def test_runtime_gives_the_token_to_the_runner_at_no_cost(sub):
    with db.tx() as c:
        rt = providers.runtime(c, "opus")
    assert rt["type"] == "subscription" and rt["provider"] == "anthropic" and rt["key"] == TOKEN
    assert rt["base_url"] == "" and rt["price"] == [0.0, 0.0, 0.0] and rt["token_visible"] is True


def test_the_acceptance_is_kept_on_edit_and_only_for_a_subscription(sub):
    with db.tx() as c:
        providers.save(c, "alice", sub, "subscription", "Abonnement", "", "")                  # field missing: kept
        assert providers.runtime(c, "opus")["token_visible"] is True and providers.runtime(c, "opus")["key"] == TOKEN
        providers.save(c, "alice", sub, "subscription", "Abonnement", "", "", token_visible=False)
        assert providers.runtime(c, "opus")["token_visible"] is False
        providers.save(c, "alice", "autre", "anthropic", "API", "", "sk-ant-api", token_visible=True)
        assert next(p for p in providers.listing(c) if p["id"] == "autre")["token_visible"] is None


def test_the_dashboard_never_calls_a_model_with_it(sub):
    with db.tx() as c:
        rt = providers.runtime(c, "haiku")
        with pytest.raises(providers.Invalid):
            providers.complete(rt, "system", "prompt")
        # translation: a subscription model is never chosen, even as the default model
        db.set_setting(c, "translation", {"offer": True, "model": "haiku"}, "test")
        g, _ = db.get_setting(c, "agents")
        db.set_setting(c, "agents", {**g, "model": "haiku"}, "test")
        assert translate.model_id(c) != "haiku"
    # request check: skipped, without a call (the transport above fails on any request)
    with db.tx() as c:
        assert challenge.check(c, {"user": "alice"}, "t", "court", "", {"slug": "x/y", "settings": {}}, model="haiku") == []


def test_no_key_problem_is_reported_for_a_subscription_without_token():
    with db.tx() as c:
        providers.save(c, "alice", "abo", "subscription", "Abonnement", "", "")
        providers.enable(c, "alice", "abo", [{"id": "opus", "name": "Opus"}])
        assert providers.default_problem(c, model="opus")


# ---------- runner ----------

SUB = {"id": "opus", "provider": "anthropic", "type": "subscription", "base_url": "", "key": TOKEN, "token_visible": True}
API = {"id": "claude-sonnet-5-5", "provider": "anthropic", "type": "anthropic", "key": "sk-ant-api-cle"}


def test_the_gateway_never_relays_the_token():
    assert gateway.upstream(SUB) == (None, None) and not gateway.uses_gateway(SUB)

    class Ctx:
        model, review_model, review_models = SUB, API, {}
    # a request from the job never lands on the subscription model, whatever name it gives
    assert gateway.pick(Ctx, "opus") is API and gateway.pick(Ctx, "claude-haiku-5-5") is API


def test_agent_env_hands_the_token_to_claude_code_only_when_accepted():
    env, local = ragent.model_env(SUB, "http://runner:7072", "jeton-du-job")
    assert not local
    # the scrub is off: it needs a bubblewrap sandbox that a hardened job container cannot create
    assert env == {"CLAUDE_CODE_OAUTH_TOKEN": TOKEN, "ANTHROPIC_MODEL": "opus", "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "0",
                   "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
    # no gateway, no API key, no other address: Claude Code reaches Anthropic itself with the token
    assert not any(k.startswith("ANTHROPIC_") and k != "ANTHROPIC_MODEL" for k in env)
    env, _ = ragent.model_env(dict(SUB, key=""), "http://runner:7072", "jeton-du-job")
    assert env == {"ANTHROPIC_MODEL": "opus"}
    env, _ = ragent.model_env(dict(SUB, token_visible=False), "http://runner:7072", "jeton-du-job")
    assert env == {"ANTHROPIC_MODEL": "opus"}                                              # not accepted: no token


def test_reviews_with_a_subscription_go_through_claude_code():
    assert review.mode(SUB) == "agent"


def test_a_subscription_run_costs_nothing():
    class Ctx:
        model = SUB
    run = ragent.Run.__new__(ragent.Run)
    run.ctx, run.local = Ctx, False
    assert run._free() and run._price({"input_tokens": 10**6, "output_tokens": 10**6}) == 0.0


def test_prepare_refuses_a_subscription_without_token_and_accepts_one_with_it():
    class Ctx:
        model, review_model, review_models = dict(SUB, key=""), None, {}
    Ctx.review_model = Ctx.model
    with pytest.raises(rmain.Failed) as e:
        rmain.Runner.prepare(None, Ctx, False)
    assert "subscription" in str(e.value)
    Ctx.model = Ctx.review_model = dict(SUB, token_visible=False)
    with pytest.raises(rmain.Failed) as e:
        rmain.Runner.prepare(None, Ctx, False)
    assert "readable by the agent's commands" in str(e.value)
    # with its token, the subscription model passes: the error that follows is about the keyless API reviewer
    Ctx.model, Ctx.review_model = SUB, dict(API, key="")
    with pytest.raises(rmain.Failed) as e:
        rmain.Runner.prepare(None, Ctx, False)
    assert "no API key" in str(e.value) and "claude-sonnet-5-5" in str(e.value)
    assert TOKEN not in json.dumps(str(e.value))


# ---------- profiles ----------

def test_a_profile_mixing_subscription_and_local_reaches_the_runner(sub, repo):
    from sqlalchemy import update
    from app import jobs, profiles, work
    from .conftest import ADMIN, web
    local = "qwen3.8-27b"
    roles = {"agent": {"model": "opus", "effort": profiles.INHERIT}, "review": {"model": local, "effort": profiles.INHERIT},
             "review_code": {"model": "sonnet", "effort": profiles.INHERIT}, "review_security": {"model": "sonnet", "effort": profiles.INHERIT},
             "study": {"model": "sonnet", "effort": profiles.INHERIT}, "onboarding": {"model": local, "effort": profiles.INHERIT}}
    with db.tx() as c:
        profiles.save(c, "alice", "abo", "Abonnement", roles, new=True)
        c.execute(update(db.repos).where(db.repos.c.id == repo).values(settings={"merge_policy": "off", "profile": "abo"}))
    assert web("admin").get("/settings?tab=agents").status_code == 200
    ref = jobs.create(ADMIN, "T", "B", "", repo)
    assert jobs.get(ADMIN, ref)["model"] == "opus"
    item = work.claim(work.runner_for(work.create_runner("runner-test", "container", "alice")))
    m, rv = item["model"], item["review_models"]
    assert m["id"] == "opus" and m["type"] == "subscription" and m["key"] == TOKEN and m["price"] == [0.0, 0.0, 0.0]
    assert rv["code"]["type"] == rv["security"]["type"] == "subscription" and rv["code"]["key"] == TOKEN
    assert item["review_model"]["id"] == local and item["review_model"]["type"] != "subscription"
    # each model goes its own way: the agent and the code reviewer to Claude Code with the token, the local reviewer
    # through the gateway; the token never reaches the gateway
    env, _ = ragent.model_env(m, "http://runner:7072", "jeton-du-job")
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == TOKEN
    assert review.mode(rv["code"]) == "agent" and gateway.upstream(rv["code"]) == (None, None)


def test_ready_made_quality_profile_takes_the_subscription_models(sub):
    from app import profiles
    with db.tx() as c:
        p = profiles.preset(c, "quality")
    assert p["roles"]["agent"]["model"] == "opus" and p["roles"]["review"]["model"] == "sonnet"
    assert p["roles"]["onboarding"]["model"] == "haiku"
