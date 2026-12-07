import csv
import hashlib
import io
import logging
from typing import List, Dict, Any, Tuple
import pypdf
import docx
from backend.ingestion.text_splitter import default_text_splitter, clean_text

logger = logging.getLogger(__name__)


def compute_content_hash(data: bytes) -> str:
    """Compute SHA-256 hash for deduplication."""
    return hashlib.sha256(data).hexdigest()


class DocumentLoader:
    """Extracts text and metadata from PDF, DOCX, TXT, and CSV files."""

    @staticmethod
    def load_pdf(file_bytes: bytes) -> List[Dict[str, Any]]:
        """Extract text from PDF pages with page numbers."""
        pages_content = []
        try:
            reader = pypdf.PdfReader(io.BytesIO(file_bytes))
            for page_idx, page in enumerate(reader.pages):
                page_text = page.extract_text() or ""
                cleaned = clean_text(page_text)
                if cleaned:
                    pages_content.append({
                        "text": cleaned,
                        "page_number": page_idx + 1,
                    })
        except Exception as e:
            logger.error(f"Error extracting PDF: {e}")
            raise ValueError(f"Failed to parse PDF document: {e}")
        return pages_content

    @staticmethod
    def load_docx(file_bytes: bytes) -> List[Dict[str, Any]]:
        """Extract text from DOCX paragraphs and tables."""
        text_parts = []
        try:
            doc = docx.Document(io.BytesIO(file_bytes))
            for para in doc.paragraphs:
                p_text = para.text.strip()
                if p_text:
                    text_parts.append(p_text)
            for table in doc.tables:
                for row in table.rows:
                    row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                    if row_text:
                        text_parts.append(row_text)
        except Exception as e:
            logger.error(f"Error extracting DOCX: {e}")
            raise ValueError(f"Failed to parse DOCX document: {e}")

        full_text = clean_text("\n\n".join(text_parts))
        if not full_text:
            return []
        return [{"text": full_text, "page_number": None}]

    @staticmethod
    def load_txt(file_bytes: bytes) -> List[Dict[str, Any]]:
        """Extract text from plain text files with encoding fallback."""
        text = ""
        for encoding in ("utf-8", "utf-8-sig", "latin-1", "cp1252"):
            try:
                text = file_bytes.decode(encoding)
                break
            except UnicodeDecodeError:
                continue

        cleaned = clean_text(text)
        if not cleaned:
            return []
        return [{"text": cleaned, "page_number": None}]

    @staticmethod
    def load_csv(file_bytes: bytes) -> List[Dict[str, Any]]:
        """Extract CSV rows into structured textual entries for semantic retrieval."""
        text = ""
        for encoding in ("utf-8", "utf-8-sig", "latin-1"):
            try:
                text = file_bytes.decode(encoding)
                break
            except UnicodeDecodeError:
                continue

        if not text:
            return []

        rows_content = []
        try:
            reader = csv.reader(io.StringIO(text))
            rows = list(reader)
            if not rows:
                return []

            headers = [h.strip() for h in rows[0]]
            for row_idx, row in enumerate(rows[1:], start=2):
                if not any(cell.strip() for cell in row):
                    continue
                # Format: "Column1: Value1 | Column2: Value2"
                entry_parts = []
                for col_idx, cell in enumerate(row):
                    col_name = headers[col_idx] if col_idx < len(headers) else f"Column_{col_idx + 1}"
                    cell_val = cell.strip()
                    if cell_val:
                        entry_parts.append(f"{col_name}: {cell_val}")
                if entry_parts:
                    rows_content.append({
                        "text": " | ".join(entry_parts),
                        "page_number": row_idx,  # Use row number for CSV citations
                    })
        except Exception as e:
            logger.error(f"Error extracting CSV: {e}")
            raise ValueError(f"Failed to parse CSV document: {e}")

        return rows_content

    @classmethod
    def load_document(cls, filename: str, file_bytes: bytes) -> List[Dict[str, Any]]:
        """Dispatch file loading based on filename extension."""
        ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
        if ext == "pdf":
            return cls.load_pdf(file_bytes)
        elif ext == "docx":
            return cls.load_docx(file_bytes)
        elif ext == "txt":
            return cls.load_txt(file_bytes)
        elif ext == "csv":
            return cls.load_csv(file_bytes)
        else:
            raise ValueError(f"Unsupported file format '.{ext}'. Supported: pdf, docx, txt, csv")

    @classmethod
    def process_and_chunk_document(
        cls,
        filename: str,
        file_bytes: bytes,
        website_id: str,
        source_id: str,
        chunk_size: int = 700,
        chunk_overlap: int = 120,
    ) -> Tuple[List[Dict[str, Any]], str]:
        """
        Extracts content, splits into chunks, and attaches full tenant metadata.
        Returns: (chunk_records, content_hash)
        """
        content_hash = compute_content_hash(file_bytes)
        raw_items = cls.load_document(filename, file_bytes)

        if not raw_items:
            raise ValueError("The uploaded document contained no readable text.")

        from backend.ingestion.text_splitter import RecursiveCharacterSplitter
        splitter = RecursiveCharacterSplitter(chunk_size=chunk_size, chunk_overlap=chunk_overlap)

        chunks_data: List[Dict[str, Any]] = []
        ext = filename.lower().rsplit(".", 1)[-1]
        chunk_counter = 0

        for item in raw_items:
            item_text = item["text"]
            page_num = item.get("page_number")
            split_texts = splitter.split_text(item_text)

            for txt in split_texts:
                if not txt.strip():
                    continue
                chunk_counter += 1
                chunks_data.append({
                    "website_id": str(website_id),
                    "source_id": str(source_id),
                    "chunk_id": chunk_counter,
                    "text": txt,
                    "document_name": filename,
                    "source_type": ext,
                    "source_url": None,
                    "page_number": page_num,
                })

        return chunks_data, content_hash
