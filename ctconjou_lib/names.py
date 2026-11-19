"""Name normalization without conflating different venues' acronyms."""
import re
import unicodedata


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold()
    value = re.sub(r"\btrans\b\.?(?=\s|$)", "transactions", value)
    value = value.replace("&", " and ")
    return " ".join(re.findall(r"[^\W_]+", value))


def base_name(name: str) -> str:
    # Parentheses in these source tables hold acronyms, dates, or article rules.
    return re.split(r"[（(]", name, maxsplit=1)[0].strip()


def source_aliases(name: str, kind: str) -> set[str]:
    aliases = {name, base_name(name)}
    for inside in re.findall(r"[（(]([^()（）]+)[）)]", name):
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9&/-]{1,23}", inside) and sum(c.isupper() for c in inside) >= 2:
            aliases.add(inside)
    if kind == "conference":
        # Covers both "STOC - ..." and "EMNLP-...", without splitting title hyphens.
        match = re.match(r"^([A-Za-z0-9&_/() ]{2,30}?)[-–—:]+\s*(.+)$", name)
        if match and (len(match[1].split()) <= 2):
            aliases.update((match[1].strip(), match[2].strip()))
            aliases.add(base_name(match[1]))
        if len(name.split()) == 1:
            aliases.add(name)
    return {a for a in aliases if normalize(a)}
