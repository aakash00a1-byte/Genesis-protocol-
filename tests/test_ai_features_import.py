"""genesis_protocol.ai.features must import, and its state manager must run.

A defaulted field declared before a non-defaulted one makes the dataclass
definition itself raise ``TypeError``, so the module never imports - and every
module that imports it (critic, goal_completion, agent_delegation,
metrics_tracker, the package ``__init__``) dies with it. The failure is at class
definition time, so nothing catches it until someone imports the package.
"""

from genesis_protocol.ai.features.conversation_state import (
    ConversationCheckpoint,
    ConversationStateManager,
)


def test_the_features_package_imports():
    import genesis_protocol.ai.features as features

    assert features.ConversationStateManager is ConversationStateManager


def test_a_checkpoint_can_be_created_from_a_live_conversation():
    manager = ConversationStateManager()
    manager.create_conversation(
        "c1", initial_messages=[{"role": "user", "content": "hi"}]
    )

    checkpoint = manager.create_checkpoint("c1", description="before fork")

    assert isinstance(checkpoint, ConversationCheckpoint)
    assert checkpoint.snapshot_id
    assert checkpoint.step_number == 0
    assert checkpoint.messages == [{"role": "user", "content": "hi"}]
    assert checkpoint.description == "before fork"
    assert checkpoint.created_at is not None
