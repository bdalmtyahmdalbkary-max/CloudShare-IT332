"""Distributed layer: node identity, Bully election, heartbeat supervision."""

from app.distributed.node import NodeState, node_state

__all__ = ["NodeState", "node_state"]