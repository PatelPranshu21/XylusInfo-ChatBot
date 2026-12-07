import re
from typing import List, Dict, Any, Optional


# Common framework error boundaries, debug crash screens, and consent banners to filter out
FRAMEWORK_NOISE_PATTERNS = [
    re.compile(r"You can provide a way better UX than this when your app throws errors[^\n]*", re.IGNORECASE),
    re.compile(r"Consider adding an error boundary to your tree to customize this screen[^\n]*", re.IGNORECASE),
    re.compile(r"The above error occurred in the <[^>]+> component[^\n]*", re.IGNORECASE),
    re.compile(r"Cannot read propert(?:y|ies) of (?:undefined|null)[^\n]*", re.IGNORECASE),
    re.compile(r"React will try to recreate this component tree from scratch[^\n]*", re.IGNORECASE),
]


def clean_text(text: str) -> str:
    """Clean unprintable characters, excessive whitespace, and normalize text."""
    if not text:
        return ""
    # Remove null bytes and non-printable control chars except \n, \t, \r
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", " ", text)
    # Strip framework error boundary and crash noise lines
    for pattern in FRAMEWORK_NOISE_PATTERNS:
        text = pattern.sub("", text)
    # Normalize multiple newlines
    text = re.sub(r"\n{3,}", "\n\n", text)
    # Replace multiple spaces with a single space (preserving newlines)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    return "\n".join(lines).strip()


class RecursiveCharacterSplitter:
    """
    Splits text recursively based on prioritized delimiters:
    1. Double newline (paragraphs)
    2. Single newline
    3. Sentence endings (. , ? , ! )
    4. Semicolon / Colon
    5. Spaces (words)
    6. Raw characters
    """

    def __init__(
        self,
        chunk_size: int = 700,
        chunk_overlap: int = 120,
        separators: Optional[List[str]] = None,
    ):
        if chunk_overlap >= chunk_size:
            raise ValueError("chunk_overlap must be less than chunk_size")
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.separators = separators or [
            "\n\n",
            "\n",
            ". ",
            "? ",
            "! ",
            "; ",
            ", ",
            " ",
            "",
        ]

    def split_text(self, text: str) -> List[str]:
        text = clean_text(text)
        if not text:
            return []
        return self._split(text, self.separators)

    def _split(self, text: str, separators: List[str]) -> List[str]:
        final_chunks: List[str] = []
        separator = separators[-1]
        new_separators: List[str] = []

        for i, sep in enumerate(separators):
            if sep == "":
                separator = ""
                break
            if sep in text:
                separator = sep
                new_separators = separators[i + 1 :]
                break

        splits = text.split(separator) if separator else list(text)

        good_splits: List[str] = []
        for s in splits:
            if not s.strip():
                continue
            if len(s) < self.chunk_size:
                good_splits.append(s)
            else:
                if new_separators:
                    sub_chunks = self._split(s, new_separators)
                    good_splits.extend(sub_chunks)
                else:
                    # Hard slice if no more separators
                    for i in range(0, len(s), self.chunk_size - self.chunk_overlap):
                        slice_chunk = s[i : i + self.chunk_size]
                        if slice_chunk.strip():
                            good_splits.append(slice_chunk)

        # Merge pieces with overlap up to chunk_size
        current_chunk: List[str] = []
        current_length = 0

        for piece in good_splits:
            piece_len = len(piece) + (len(separator) if current_chunk else 0)
            if current_length + piece_len <= self.chunk_size:
                current_chunk.append(piece)
                current_length += piece_len
            else:
                if current_chunk:
                    merged = separator.join(current_chunk).strip()
                    if merged:
                        final_chunks.append(merged)

                    # Build overlap from the tail of current_chunk
                    overlap_chunk: List[str] = []
                    overlap_length = 0
                    for item in reversed(current_chunk):
                        item_len = len(item) + (len(separator) if overlap_chunk else 0)
                        if overlap_length + item_len <= self.chunk_overlap:
                            overlap_chunk.insert(0, item)
                            overlap_length += item_len
                        else:
                            break
                    current_chunk = overlap_chunk
                    current_length = overlap_length

                current_chunk.append(piece)
                current_length += len(piece) + (len(separator) if len(current_chunk) > 1 else 0)

        if current_chunk:
            merged = separator.join(current_chunk).strip()
            if merged:
                final_chunks.append(merged)

        return final_chunks


default_text_splitter = RecursiveCharacterSplitter(chunk_size=700, chunk_overlap=120)
