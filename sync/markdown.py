"""Turns the Markdown of a note into HTML for Anki."""

import hashlib
import html
import re
import urllib.request
from urllib.parse import quote

from sync.config import SLUG

FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
LIST_ITEM = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$")
RULE = re.compile(r"\s*([-*_])(\s*\1){2,}\s*")
CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")


def esc(text):
    return html.escape(text, quote=False)


class Converter:
    """Turns the Markdown used in the vault into HTML for one note."""

    def __init__(self, vault_name, find_image):
        self.vault_name = vault_name
        self.find_image = find_image  # name -> Path, or None
        self.images = {}  # file name in Anki -> Path
        self.missing_images = []

    def obsidian_link(self, target):
        return ("obsidian://open?vault=" + quote(self.vault_name, safe="")
                + "&file=" + quote(target, safe=""))

    def image(self, name, size=""):
        path = self.find_image(name)
        if path is None:
            self.missing_images.append(name)
            return f"[Image not found: {esc(name)}]"
        # The hash makes a changed picture a new file, so phones don't show the old one.
        digest = hashlib.sha1(path.read_bytes()).hexdigest()[:10]
        media = f"{SLUG}-{digest}{path.suffix.lower()}"
        self.images[media] = path
        width = re.match(r"\s*(\d+)", size)
        return f'<img src="{media}"' + (f' width="{width.group(1)}"' if width else "") + ">"

    def inline(self, text):
        """Code, formulas, images and links are set aside so that nothing else touches them."""
        kept = []

        def keep(value):
            kept.append(value)
            return f"\x00{len(kept) - 1}\x00"

        def wikilink(m):
            target, _, label = m.group(1).partition("|")
            target = target.strip()
            label = label.strip() or target.lstrip("#").replace("#", " > ")
            if target.startswith("#"):
                return esc(label)
            return keep(f'<a href="{html.escape(self.obsidian_link(target))}">') + esc(label) + keep("</a>")

        def weblink(m):
            return keep(f'<a href="{html.escape(html.unescape(m.group(2)))}">') + m.group(1) + keep("</a>")

        def embed(m):
            name, _, size = m.group(1).partition("|")
            return keep(self.image(name.strip(), size))

        s = text.replace("\x00", "")
        s = CODE_SPAN.sub(lambda m: keep(f"<code>{esc(m.group(2).strip())}</code>"), s)
        s = re.sub(r"\$\$(.+?)\$\$", lambda m: keep(f"\\[{esc(m.group(1))}\\]"), s)
        s = re.sub(r"(?<![\\$\w])\$(?=[^\s$])([^$]*?)(?<=[^\s\\])\$(?![\d$])",
                   lambda m: keep(f"\\({esc(m.group(1))}\\)"), s)
        s = re.sub(r"!\[\[([^\]]+)\]\]", embed, s)
        s = re.sub(r"!\[[^\]]*\]\((https?://[^\s)]+)\)",
                   lambda m: keep(f'<img src="{html.escape(m.group(1))}">'), s)
        s = re.sub(r"!\[([^\]]*)\]\(<?([^)>]+)>?\)",
                   lambda m: keep(self.image(urllib.request.unquote(m.group(2).strip()), m.group(1))), s)
        # The label is escaped inside wikilink(), so these must not be escaped twice.
        parts, pos = [], 0
        for m in re.finditer(r"\[\[([^\]]+)\]\]", s):
            parts += [esc(s[pos:m.start()]), wikilink(m)]
            pos = m.end()
        s = "".join(parts) + esc(s[pos:])
        s = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", weblink, s)
        s = re.sub(r"\\([\\`*_{}\[\]()#+.!~|>$=-])", lambda m: keep(m.group(1)), s)
        s = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"<b>\1</b>", s)
        s = re.sub(r"(?<!\w)__(?=\S)(.+?)(?<=\S)__(?!\w)", r"<b>\1</b>", s)
        s = re.sub(r"(?<![\w*])\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?![\w*])", r"<i>\1</i>", s)
        s = re.sub(r"(?<!\w)_(?=[^\s_])(.+?)(?<=[^\s_])_(?!\w)", r"<i>\1</i>", s)
        s = re.sub(r"~~(?=\S)(.+?)(?<=\S)~~", r"<s>\1</s>", s)
        s = re.sub(r"==(?=\S)(.+?)(?<=\S)==", r"<mark>\1</mark>", s)
        for _ in range(5):  # kept parts can sit inside other kept parts
            s = re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], s)
        return s

    def blocks(self, lines):
        out, i = [], 0

        def is_table(n):
            return (lines[n].lstrip().startswith("|") and n + 1 < len(lines)
                    and re.fullmatch(r"\s*\|?[\s:|-]*-[\s:|-]*\|?\s*", lines[n + 1]))

        def starts_block(n):
            line = lines[n]
            return (not line.strip() or FENCE.match(line) or LIST_ITEM.match(line)
                    or re.match(r"#{1,6}\s", line) or line.startswith(">")
                    or line.strip().startswith("$$") or RULE.fullmatch(line) or is_table(n))

        while i < len(lines):
            line = lines[i]
            if not line.strip():
                i += 1
            elif FENCE.match(line):
                code, i = read_fence(lines, i)
                out.append(f"<pre><code>{esc(chr(10).join(code))}</code></pre>")
            elif line.strip().startswith("$$") and line.count("$$") == 1:
                formula = [line.strip()[2:]]
                i += 1
                while i < len(lines) and "$$" not in lines[i]:
                    formula.append(lines[i])
                    i += 1
                if i < len(lines):
                    formula.append(lines[i].replace("$$", ""))
                    i += 1
                out.append(f"<p>\\[{esc(' '.join(formula).strip())}\\]</p>")
            elif re.match(r"#{1,6}\s", line):
                out.append(f"<h3>{self.inline(line.lstrip('#').strip())}</h3>")
                i += 1
            elif RULE.fullmatch(line):
                out.append("<hr>")
                i += 1
            elif line.startswith(">"):
                quoted = []
                while i < len(lines) and lines[i].startswith(">"):
                    quoted.append(re.sub(r"^>\s?", "", lines[i]))
                    i += 1
                callout = re.match(r"\[!([\w-]+)\][+-]?\s*(.*)$", quoted[0])
                if callout:
                    quoted[0] = f"**{callout.group(2).strip() or callout.group(1).capitalize()}**"
                out.append(f"<blockquote>{self.blocks(quoted)}</blockquote>")
            elif is_table(i):
                rows = ["<tr>" + "".join(f"<th>{c}</th>" for c in self.cells(line)) + "</tr>"]
                i += 2
                while i < len(lines) and lines[i].lstrip().startswith("|"):
                    rows.append("<tr>" + "".join(f"<td>{c}</td>" for c in self.cells(lines[i])) + "</tr>")
                    i += 1
                # Anki's editor adds <tbody> when it opens a note. Without it here, every sync would see a change.
                out.append("<table><tbody>" + "".join(rows) + "</tbody></table>")
            elif LIST_ITEM.match(line):
                i = self.list_block(lines, i, out)
            else:
                para = [self.inline(line.strip())]
                i += 1
                while i < len(lines) and not starts_block(i):
                    para.append(self.inline(lines[i].strip()))
                    i += 1
                out.append("<p>" + "<br>".join(para) + "</p>")
        return "\n".join(out)

    def cells(self, row):
        # A | inside code or a link does not end the cell.
        row = re.sub(r"`[^`]*`|\[\[[^\]]*\]\]", lambda m: m.group(0).replace("\\|", "|").replace("|", "\x01"), row)
        row = row.strip().removeprefix("|").removesuffix("|").replace("\\|", "\x01")
        return [self.inline(c.replace("\x01", "|").strip()) for c in row.split("|")]

    def list_block(self, lines, i, out):
        items = []  # (indent, tag, html)
        while i < len(lines):
            line = lines[i]
            m = LIST_ITEM.match(line)
            if m:
                indent = len(m.group(1).replace("\t", "    "))
                text = re.sub(r"^\[([ xX])\]\s+", lambda b: "☐ " if b.group(1) == " " else "☑ ", m.group(3))
                items.append([indent, "ol" if m.group(2)[0].isdigit() else "ul", self.inline(text)])
                i += 1
            elif not line.strip():
                # A blank line only ends the list if no item or indented text follows.
                nxt = next((n for n in range(i, len(lines)) if lines[n].strip()), None)
                if nxt is None or not (LIST_ITEM.match(lines[nxt]) or lines[nxt].startswith(("  ", "\t"))):
                    break
                i = nxt
            elif FENCE.match(line) and line.startswith((" ", "\t")):
                margin = len(line) - len(line.lstrip())
                code, i = read_fence(lines, i)
                code = [c[margin:] if not c[:margin].strip() else c for c in code]
                items[-1][2] += f"<pre><code>{esc(chr(10).join(code))}</code></pre>"
            elif FENCE.match(line) or re.match(r"#{1,6}\s|>", line):
                break
            else:
                items[-1][2] += "<br>" + self.inline(line.strip())
                i += 1

        stack = []
        html_out = []
        for indent, tag, content in items:
            while len(stack) > 1 and indent < stack[-1][0]:
                html_out.append(f"</li></{stack.pop()[1]}>")
            if stack and indent <= stack[-1][0] and tag != stack[-1][1]:
                html_out.append(f"</li></{stack.pop()[1]}>")
            if not stack or indent > stack[-1][0]:
                stack.append((indent, tag))
                html_out.append(f"<{tag}><li>{content}")
            else:
                html_out.append(f"</li><li>{content}")
        while stack:
            html_out.append(f"</li></{stack.pop()[1]}>")
        out.append("".join(html_out))
        return i


def read_fence(lines, i):
    """Return the code of the fence that starts at line i, and the line after it."""
    mark = FENCE.match(lines[i]).group(1)
    end = re.compile(rf"\s*{re.escape(mark[0])}{{{len(mark)},}}\s*")
    code = []
    i += 1
    while i < len(lines) and not end.fullmatch(lines[i]):
        code.append(lines[i])
        i += 1
    return code, i + 1


def strip_comments(lines):
    """Remove %% comments %% and HTML comments, but not inside code."""
    out, buffer, n = [], [], 0

    def flush():
        text = "\n".join(buffer)
        code = []

        def keep(m):
            code.append(m.group(0))
            return f"\x02{len(code) - 1}\x02"
        text = CODE_SPAN.sub(keep, text)
        text = re.sub(r"%%.*?%%|<!--.*?-->", "", text, flags=re.S)
        out.extend(re.sub(r"\x02(\d+)\x02", lambda m: code[int(m.group(1))], text).split("\n"))
        buffer.clear()

    while n < len(lines):
        if FENCE.match(lines[n]):
            if buffer:
                flush()
            _, after = read_fence(lines, n)
            out.extend(lines[n:after])
            n = after
        else:
            buffer.append(lines[n])
            n += 1
    if buffer:
        flush()
    return out
