"""
Jarvis V2 — Obsidian Vault Integration
Indexes markdown files at startup, searches by keyword on demand.
"""

import os
import re


class VaultIndex:
    def __init__(self, vault_path: str, exclude: list[str] | None = None):
        self.vault_path = vault_path
        # Relativ zum Vault-Root: Ordner oder Dateien, die nie indexiert werden (z.B. "10_AURYX")
        self.exclude = {os.path.normpath(e) for e in (exclude or [])}
        self.files: list[dict] = []
        self._build_index()

    def _build_index(self):
        if not self.vault_path or not os.path.isdir(self.vault_path):
            print(f"[vault] Pfad nicht gefunden: {self.vault_path}", flush=True)
            return

        for root, dirs, files in os.walk(self.vault_path):
            rel_root = os.path.relpath(root, self.vault_path)
            dirs[:] = [d for d in dirs if not d.startswith(".")
                       and os.path.normpath(os.path.join(rel_root, d)) not in self.exclude]
            for fname in files:
                if not fname.endswith(".md"):
                    continue
                fpath = os.path.join(root, fname)
                rel = os.path.relpath(fpath, self.vault_path)
                if os.path.normpath(rel) in self.exclude:
                    continue
                try:
                    with open(fpath, "r", encoding="utf-8") as f:
                        content = f.read()
                except Exception:
                    continue

                title = fname.replace(".md", "")
                heading = ""
                for line in content.split("\n"):
                    if line.startswith("# "):
                        heading = line[2:].strip()
                        break

                self.files.append({
                    "path": rel,
                    "title": title,
                    "heading": heading or title,
                    "content": content,
                    "words": self._tokenize(f"{title} {heading} {content}"),
                })

        print(f"[vault] {len(self.files)} Notizen indexiert aus {self.vault_path}", flush=True)

    def _tokenize(self, text: str) -> set[str]:
        return set(re.findall(r'[a-zäöüß]{3,}', text.lower()))

    def search(self, query: str, max_results: int = 5, max_chars: int = 6000) -> list[dict]:
        query_words = self._tokenize(query)
        if not query_words:
            return []

        scored = []
        for f in self.files:
            hits = query_words & f["words"]
            if hits:
                score = len(hits) / len(query_words)
                title_lower = f["title"].lower()
                if any(w in title_lower for w in query_words):
                    score += 0.5
                scored.append((score, f))

        scored.sort(key=lambda x: -x[0])
        results = []
        total_chars = 0
        for score, f in scored[:max_results]:
            content = f["content"]
            if total_chars + len(content) > max_chars:
                content = content[:max_chars - total_chars] + "\n[... gekürzt]"
            total_chars += len(content)
            results.append({
                "path": f["path"],
                "title": f["title"],
                "content": content,
                "score": round(score, 2),
            })
            if total_chars >= max_chars:
                break

        return results

    def get_overview(self) -> str:
        if not self.files:
            return "Kein Obsidian Vault verfügbar."

        folders: dict[str, list[str]] = {}
        for f in self.files:
            folder = os.path.dirname(f["path"]) or "Root"
            folders.setdefault(folder, []).append(f["title"])

        lines = [f"Vault: {len(self.files)} Notizen"]
        for folder, titles in sorted(folders.items()):
            lines.append(f"  {folder}/: {', '.join(titles[:5])}" +
                        (f" (+{len(titles)-5})" if len(titles) > 5 else ""))
        return "\n".join(lines)


class MultiVaultRegistry:
    """
    Multi-Vault Registry mit harter Pfad-Isolation pro Kontext.

    Architektur-Prinzip (load-bearing):
    - Jeder Kontext hält genau einen VaultIndex, fest an einen Root-Pfad gebunden.
    - Es gibt KEINE search_all()-Methode und KEINEN Codepfad, der mehrere
      Indizes gleichzeitig durchsucht.
    - Sicherheit entsteht durch fehlenden Code-Pfad, nicht durch Keyword-Filter.
    """

    def __init__(self, contexts: dict):
        # contexts = {"auryx": {"vault_path": "...", "label": "..."}, "aigg": {...}}
        self.indices: dict[str, VaultIndex] = {
            name: VaultIndex(cfg["vault_path"], cfg.get("exclude", []))
            for name, cfg in contexts.items()
        }
        self.labels: dict[str, str] = {
            name: cfg.get("label", name) for name, cfg in contexts.items()
        }
        # Hard guarantee: jeder Index ist physisch an seinen Root-Pfad gebunden
        for name, idx in self.indices.items():
            assert idx.vault_path == contexts[name]["vault_path"], (
                f"VaultIndex path mismatch for context '{name}'"
            )

    def search(self, query: str, context: str, **kwargs) -> list[dict]:
        if context not in self.indices:
            raise ValueError(f"Unknown context: {context}")
        return self.indices[context].search(query, **kwargs)

    def get_overview(self, context: str) -> str:
        if context not in self.indices:
            return f"Unbekannter Kontext: {context}"
        return f"== {self.labels[context]} ==\n" + self.indices[context].get_overview()

    def list_contexts(self) -> list[str]:
        return list(self.indices.keys())
