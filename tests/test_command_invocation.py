"""Command frontmatter: only /ticket-init is owner-typed only (CH-54)."""
import os
import re
import unittest

ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), ".."))
FIELD = re.compile(r"^disable-model-invocation:\s*true\s*$", re.M)


def frontmatter(name):
    with open(os.path.join(ROOT, "commands", name), encoding="utf-8") as f:
        text = f.read()
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert m, name + " has no frontmatter"
    return m.group(1)


class CommandInvocation(unittest.TestCase):
    def test_ticket_init_is_owner_only(self):
        self.assertRegex(frontmatter("ticket-init.md"), FIELD)

    def test_close_ticket_stays_model_invocable(self):
        self.assertNotIn("disable-model-invocation", frontmatter("close-ticket.md"))


if __name__ == "__main__":
    unittest.main()
