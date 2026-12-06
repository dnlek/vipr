from vipr.pilot.loop import LoopMemory, why_idle


class Events:
    def event(self, line):
        pass


def test_inline_step_idle_text_says_retag(tmp_path):
    (tmp_path / ".autopilot" / "gates").mkdir(parents=True)
    (tmp_path / "todo.md").write_text("## #7 Pack\n- [ ] **a. Inl** (S; inline)\n")
    raw = tmp_path / "raw"
    raw.write_text("")
    why_idle(LoopMemory(), tmp_path, Events(), raw, "AUTOPILOT: IDLE", "none")
    text = (tmp_path / ".autopilot" / "why-idle").read_text()
    assert "retag haiku/sonnet or /next" in text
