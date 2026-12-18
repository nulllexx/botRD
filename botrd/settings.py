import re
import unicodedata
from pathlib import Path

import msgspec


class Tag(msgspec.Struct):
    id: str
    name: str = ""


class Blocklist(msgspec.Struct):
    words: list[str] = []
    tags: list[Tag] = []


class Guild(msgspec.Struct, rename="camel"):
    forum_id: str | None = None
    role_id: str | None = None
    phase: int = 0
    lists: dict[str, Blocklist] = {}

    def __post_init__(self):
        for key in ("1", "2"):
            if key not in self.lists:
                self.lists[key] = Blocklist()


class Settings(msgspec.Struct, rename="camel"):
    guilds: dict[str, Guild] = {}
    commands_hash: str | None = None
    community_hash: str | None = None

    @classmethod
    def load(cls, path: Path):
        try:
            raw = msgspec.json.decode(path.read_bytes())
        except FileNotFoundError:
            return cls()
        if "guilds" not in raw:
            raw = {"guilds": raw}
        return msgspec.convert(raw, cls)

    def save(self, path: Path):
        tmp = path.with_name(path.name + ".tmp")
        data = {"guilds": self.guilds, "commandsHash": self.commands_hash}
        if self.community_hash is not None:
            data["communityHash"] = self.community_hash
        tmp.write_bytes(msgspec.json.encode(data))
        tmp.replace(path)


tokens = re.compile(r"\w+").findall


class Matcher:
    """Follow shared phrase prefixes only while the next token matches."""

    def __init__(self, rules: Blocklist):
        self.tags = {tag.id: tag.name for tag in rules.tags}
        self.symbols = []
        self.root = {}
        for word in rules.words:
            if not word:
                continue
            lower = word.lower()
            if any(not (c.isspace() or c == "\ufeff" or unicodedata.category(c)[0] in "LNP")
                   for c in word):
                self.symbols.append(lower)
                continue
            node = self.root
            for part in tokens(lower):
                node = node.setdefault(part, {})
            if node is not self.root:
                node[None] = word

    @property
    def has_words(self):
        return bool(self.root or self.symbols)

    def find(self, text: str):
        lower = text.lower()
        for symbol in self.symbols:
            if symbol in lower:
                return symbol
        if not self.root:
            return None
        parts = tokens(lower)
        for i, part in enumerate(parts):
            node = self.root.get(part)
            while node:
                if None in node:
                    return node[None]
                i += 1
                if i == len(parts):
                    break
                node = node.get(parts[i])
        return None


def clip(text, limit):
    encoded = text.encode("utf-16-le")
    if len(encoded) <= limit * 2:
        return text
    return encoded[: (limit - 1) * 2].decode("utf-16-le", "ignore") + "…"
