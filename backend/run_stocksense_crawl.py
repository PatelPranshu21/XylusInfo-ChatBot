import time
import uuid
from backend.database.postgres import get_sync_db
from backend.database.models import Website, CrawlJob
from backend.ingestion.crawl_manager import crawl_manager
from backend.rag.retriever import tenant_retriever
from backend.rag.chain import GroqRAGService

session = get_sync_db()
website_id = uuid.UUID("73d893a2-e473-4e6a-9dec-4043cb2032fb")
website = session.query(Website).filter(Website.id == website_id).first()
print(f"Target Website: {website.website_name} ({website.website_url})")

# Enqueue crawl job
job = crawl_manager.enqueue_crawl_job(
    website_id=website_id,
    website_url=website.website_url,
    db=session,
    max_depth=2,
    max_pages=20,
    allow_simultaneous=True,
)
job_id = job.id
print(f"Enqueued Crawl Job ID: {job_id}")

# Wait for completion
max_wait = 120
start_time = time.time()
while time.time() - start_time < max_wait:
    session.expire_all()
    current_job = session.query(CrawlJob).filter(CrawlJob.id == job_id).first()
    print(f"[{int(time.time() - start_time)}s] Status: {current_job.status} | Discovered: {current_job.pages_discovered} | Crawled: {current_job.pages_crawled} | Chunks: {current_job.total_chunks}")
    if current_job.status in ("completed", "partially_completed", "failed"):
        break
    time.sleep(3)

print("\n--- FINAL CRAWL JOB RESULT ---")
print(f"Status: {current_job.status}")
print(f"Pages Discovered: {current_job.pages_discovered}")
print(f"Pages Crawled: {current_job.pages_crawled}")
print(f"Total Chunks: {current_job.total_chunks}")
if current_job.error_message:
    print(f"Error: {current_job.error_message}")

# Test Retrieval
print("\n" + "="*50)
print("TEST 1: Detailed Question Retrieval & LLM Generation")
q_detailed = "Which technical indicators are available in StockSense, and how are they used?"
print(f"Query: {q_detailed}")

retrieved_chunks = tenant_retriever.retrieve(
    website_id=str(website_id),
    query=q_detailed,
    top_k=8,
)
print(f"Retrieved {len(retrieved_chunks)} chunks:")
for i, c in enumerate(retrieved_chunks, 1):
    score = c.get("score")
    snippet = c.get("text", "").replace("\n", " ")[:120]
    print(f"  [{i}] (Score: {score}) {snippet}...")

rag_service = GroqRAGService()
history = []
answer_detailed, sources_detailed = rag_service.generate_answer(
    website_name=website.website_name,
    user_question=q_detailed,
    chunks=retrieved_chunks,
    conversation_history=history,
)
print(f"\nAI Response:\n{answer_detailed}")

print("\n" + "="*50)
print("TEST 2: General Question Retrieval & LLM Generation")
q_general = "What is StockSense and what does it do?"
print(f"Query: {q_general}")

retrieved_general = tenant_retriever.retrieve(
    website_id=str(website_id),
    query=q_general,
    top_k=8,
)
print(f"Retrieved {len(retrieved_general)} chunks:")
for i, c in enumerate(retrieved_general, 1):
    score = c.get("score")
    snippet = c.get("text", "").replace("\n", " ")[:120]
    print(f"  [{i}] (Score: {score}) {snippet}...")

answer_general, sources_general = rag_service.generate_answer(
    website_name=website.website_name,
    user_question=q_general,
    chunks=retrieved_general,
    conversation_history=history,
)
print(f"\nAI Response:\n{answer_general}")

session.close()
