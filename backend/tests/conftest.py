import io
import pytest
from fastapi.testclient import TestClient
from backend.main import app
from backend.config import settings
from backend.database.postgres import get_sync_db, init_db_sync
from backend.database.qdrant import qdrant_service
from backend.database.models import Website, WebsiteSource, Conversation, Message

ADMIN_HEADERS = {"X-Admin-Api-Key": settings.admin_api_key}


@pytest.fixture(scope="session", autouse=True)
def setup_databases():
    """Ensure database tables and Qdrant collection are initialized."""
    init_db_sync()
    qdrant_service.init_collection()
    yield


@pytest.fixture
def client():
    """FastAPI test client instance."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def db_session():
    """Synchronous database session for tests."""
    session = get_sync_db()
    yield session
    session.close()


def create_sample_pdf_bytes(title: str, content: str) -> bytes:
    """Helper to generate a real PDF binary in-memory for testing."""
    import pypdf
    writer = pypdf.PdfWriter()
    # Add a blank page and insert text
    page = writer.add_blank_page(width=612, height=792)
    
    # Simple valid PDF stream
    pdf_stream = io.BytesIO()
    writer.write(pdf_stream)
    
    # Or write a clean text PDF structure
    raw_pdf = f"""%PDF-1.4
1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj
2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj
3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj
4 0 obj << /Length {len(content) + 50} >> stream
BT
/F1 12 Tf
72 712 Td
({title} - {content}) Tj
ET
endstream
endobj
5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj
xref
0 6
0000000000 65535 f 
0000000010 00000 n 
0000000060 00000 n 
0000000117 00000 n 
0000000240 00000 n 
0000000340 00000 n 
trailer << /Size 6 /Root 1 0 R >>
startxref
430
%%EOF"""
    return raw_pdf.encode("latin-1")
