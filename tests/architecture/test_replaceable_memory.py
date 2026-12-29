"""Runtime adapters keep topic review and cache approval under host control."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from somi.cli.review import handle_review_command
from somi.contracts import TopicDocument
from somi.core.errors import PluginError
from somi.core.runtime.assembly import SomiRuntime
from somi.plugins.memory import ExperienceEngine


class InMemoryTopics:
    def __init__(self):
        self.docs = {}
        self.fail = False

    def list_topics(self):
        return list(self.docs)

    def load(self, topic):
        return deepcopy(self.docs.get(topic))

    def save(self, topic, document):
        if self.fail:
            raise OSError("unavailable")
        self.docs[topic] = deepcopy(document)


def test_replaceable_memory_and_human_review(tmp_path):
    store = InMemoryTopics()
    scores = Mock(return_value=1.0)
    memory = Mock()
    factory = Mock()
    vault = tmp_path / "vault"
    rt = SomiRuntime.build(
        space_dir=vault,
        body="cartesian",
        backend_override=Mock(embodiment_id="sim_tabletop_cartesian_v1"),
        brain_factory=factory,
        topic_store=store,
        experience_scorer=scores,
        brain_memory=memory,
    )
    try:
        assert factory.call_args.args[0].memory is memory
        dispatch = rt.arbiter.dispatch
        original = (vault / "experience/grasping.md").read_bytes()
        proposal = dispatch(
            "propose_experience",
            dict(topic="grasping", title="Contact", lesson="Check both fingers"),
        )
        key = proposal["entry"]["entry_id"]
        assert not proposal["entry"]["human_approved"]
        assert not dispatch("search_experience", dict(query="custom"))["matches"]
        assert not dispatch("read_experience", dict(topic="grasping"))["entries"]
        assert rt.exp_engine.search("Contact", include_unreviewed=True)["matches"]
        scores.assert_not_called()
        with pytest.raises(PluginError):
            dispatch("approve_experience", dict(entry_id=key))
        store.fail = True
        with pytest.raises(OSError):
            handle_review_command("/approve", rt.exp_engine, None)
        assert not rt.exp_engine.search("custom")["matches"]
        store.fail = False
        handle_review_command("/approve grasping/" + key, rt.exp_engine, None)
        assert dispatch("search_experience", dict(query="custom"))["matches"][0]["entry_id"] == key
        assert scores.call_args.args[1].lessons == ("Check both fingers",)
        dispatch(
            "revise_experience", dict(topic="grasping", entry_id=key, lesson="Verify both contacts")
        )
        assert not dispatch("search_experience", dict(query="custom"))["matches"]
        handle_review_command("/reject grasping/" + key, rt.exp_engine, None)
        assert not rt.exp_engine.list_pending()
        assert not rt.exp_engine.search("custom")["matches"]
        assert scores.call_count == 1
        assert (vault / "experience/grasping.md").read_bytes() == original
        assert any(e.tool == "propose_experience" for e in rt.audit.read_all())
    finally:
        rt.close()
    memory.close.assert_not_called()


def test_rank_only_approved_entries(tmp_path):
    scorer = Mock(side_effect=lambda _, entry: {"A": 1, "B": 3, "C": 0}[entry.title])
    engine = ExperienceEngine(tmp_path, scorer=scorer)
    for title in "ABC":
        item = engine.propose(topic="demo", title=title, lesson="test")
        engine.approve_entry("demo", item["entry"]["entry_id"])
    assert [m["title"] for m in engine.search("unrelated")["matches"]] == ["B", "A"]
    assert len(engine.search("unrelated", limit=1)["matches"]) == 1
    scorer.side_effect = None
    scorer.return_value = float("nan")
    with pytest.raises(PluginError, match="finite"):
        engine.search("unrelated")


def test_storage_keys_checked_before_access(tmp_path):
    store = InMemoryTopics()
    engine = ExperienceEngine(tmp_path, topic_store=store)
    with pytest.raises(PluginError, match="invalid topic"):
        engine.propose(topic="../other", title="A", lesson="test")
    assert not store.docs
    store.docs["demo"] = TopicDocument(topic="other", title="Other")
    with pytest.raises(PluginError, match="different document"):
        engine.read_topic("demo")
