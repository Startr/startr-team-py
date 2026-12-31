"""Bridges — a chat platform on one side, an agent's room on the other.

A bridge carries a person's messages to an agent and the agent's answers back.
It decides who may talk (an allowlist, never "anyone"), and it never logs what
was said. ``signal_space`` joins one Signal account to one AI-UI Space.
"""
