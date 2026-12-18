"""Session state for one MovieLens demo profile or authenticated site account."""
from dataclasses import dataclass, field


@dataclass
class SessionState:
    user_id: int | str
    action: str | None = None
    filters: dict = field(default_factory=dict)
    last_items: list[dict] = field(default_factory=list)
    last_seed: dict | None = None
    choices: list[dict] = field(default_factory=list)
    choice_filters: dict = field(default_factory=dict)
    chat_history: list[dict] = field(default_factory=list)
    recent_turns: list[dict] = field(default_factory=list)
    task_request: str = ""

    def reset(self):
        self.action = None
        self.filters.clear()
        self.last_items.clear()
        self.last_seed = None
        self.clear_choices()
        self.chat_history.clear()
        self.recent_turns.clear()
        self.task_request = ""

    def remember_turn(self, user_text, reply):
        self.recent_turns.append({"user": user_text[:1000], "assistant": reply[:600]})
        del self.recent_turns[:-6]

    def clear_choices(self):
        self.choices.clear()
        self.choice_filters.clear()

    def remember_chat(self, user_text, reply):
        self.chat_history.append({"user": user_text, "assistant": reply})
        del self.chat_history[:-4]

    def context(self):
        # Position is sufficient for references. Keep rating values and results local.
        return {"active_action": self.action, "active_filters": self.filters,
                "list_length": len(self.last_items), "has_seed": self.last_seed is not None,
                "choice_count": len(self.choices), "recent_chat": self.chat_history.copy(),
                "recent_turns": self.recent_turns.copy(), "task_request": self.task_request}
