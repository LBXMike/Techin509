"""A scripted stand-in for the model, shared by the tests.

Scripted(reply1, reply2, ...) plays the replies back in order and records every list
of messages it was sent, so a test can check exactly what the model saw.
"""


def tool_use(name, args, call_id="t1"):
    """A reply in which the model asks for a tool."""
    return {"role": "assistant", "stop_reason": "tool_use",
            "content": [{"type": "tool_use", "id": call_id, "name": name, "input": args}]}


def text(answer):
    """A reply in which the model answers."""
    return {"role": "assistant", "stop_reason": "end_turn",
            "content": [{"type": "text", "text": answer}]}


class Scripted:
    """A fake model that plays back replies in order and records what it was sent."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []  # the messages of each call
        self.tools = []  # the tool declarations of each call ([] = the search check's question)

    def __call__(self, messages, declarations):
        self.calls.append([dict(m) for m in messages])
        self.tools.append(list(declarations))
        return self.replies.pop(0)


def broken_model(error):
    """A model whose every call raises `error` (network down, bad key, ...)."""
    def chat_fn(messages, declarations):
        raise error
    return chat_fn
