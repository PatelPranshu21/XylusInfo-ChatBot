import json
import os
import sys
import time
import requests

from backend.config import settings
from backend.database.qdrant import qdrant_service
from backend.database.postgres import SyncSessionLocal
from backend.database.models import WebsiteSource, CrawlJob
from qdrant_client.http import models

BACKEND_URL = os.environ.get("BACKEND_URL", "http://localhost:8000")
ADMIN_KEY = os.environ.get("ADMIN_API_KEY", "8SdrtzwLLEIigcQaXnVh-PjztUnX9lVnI2gcUtxurCM")
COLLECTION_NAME = settings.qdrant_collection

HEADERS = {
    "X-Admin-Api-Key": ADMIN_KEY,
    "Content-Type": "application/json"
}

WEBSITES = {
    "HireFlow AI": {
        "id": "6c57108e-25b9-4805-9ebf-8059b4b715dc",
        "public_id": "pub_79cdef7301b855175cfa5f57",
        "url": "http://host.docker.internal:3000/",
        "qa_tests": [
            {
                "topic": "STAR Framework",
                "question": "What is the STAR framework mentioned on the site and how is it used for interview preparation?"
            },
            {
                "topic": "Pricing Details",
                "question": "What are the pricing tiers and plans available on HireFlow AI, and what does each plan include?"
            },
            {
                "topic": "Free Trial / Credit Card",
                "question": "Is a credit card required for the free trial of HireFlow AI?"
            }
        ]
    },
    "GitHub Analyzer": {
        "id": "0e1ea6a5-39ef-49bb-9714-53ddbae94ce4",
        "public_id": "pub_f0d3b7354bfd37aae0956c64",
        "url": "http://host.docker.internal:3001/",
        "qa_tests": [
            {
                "topic": "Repositories Overview",
                "question": "Which repositories or developer projects are analyzed or displayed on GitHub Analyzer?"
            },
            {
                "topic": "AI Insights & Metrics",
                "question": "What AI insights, metrics, or developer evaluations does GitHub Analyzer provide?"
            },
            {
                "topic": "Platform Features",
                "question": "What are the main features and analysis tools provided by GitHub Analyzer?"
            }
        ]
    },
    "StockSense": {
        "id": "73d893a2-e473-4e6a-9dec-4043cb2032fb",
        "public_id": "pub_216a229285ee4aefb7b21bd6",
        "url": "http://host.docker.internal:5173/",
        "qa_tests": [
            {
                "topic": "Technical Indicators",
                "question": "Which technical indicators are available in StockSense, and how are they used?"
            },
            {
                "topic": "Order Types",
                "question": "What order types are supported for trading in StockSense?"
            },
            {
                "topic": "Market Indices",
                "question": "Which market indices are tracked or displayed on StockSense?"
            }
        ]
    }
}

def get_qdrant_count(website_id: str) -> int:
    try:
        return qdrant_service.count_website_chunks(website_id)
    except Exception as e:
        print(f"Error getting count for {website_id}: {e}")
        return -1

def trigger_crawl(website_id: str):
    url = f"{BACKEND_URL}/api/websites/{website_id}/crawl"
    res = requests.post(url, headers=HEADERS, json={})
    if res.status_code not in (200, 202):
        print(f"Trigger failed for {website_id}: {res.status_code} {res.text}")
        return None
    return res.json()

def poll_crawl_status(website_id: str, timeout_sec: int = 240):
    url = f"{BACKEND_URL}/api/websites/{website_id}/crawl-status/"
    start = time.time()
    last_status = None
    while time.time() - start < timeout_sec:
        res = requests.get(url, headers=HEADERS)
        if res.status_code == 200:
            data = res.json()
            status = data.get("status")
            if status != last_status:
                print(f"  [{website_id[:8]}] Status: {status} (Discovered: {data.get('pages_discovered')}, Crawled: {data.get('pages_crawled')}, Chunks: {data.get('total_chunks')})")
                last_status = status
            if status in ("completed", "failed"):
                return data
        time.sleep(3)
    return {"status": "timeout", "error_message": f"Timed out after {timeout_sec}s"}

def inspect_website_sources_db(website_id: str):
    db = SyncSessionLocal()
    try:
        sources = db.query(WebsiteSource).filter(WebsiteSource.website_id == website_id).all()
        source_data = []
        for s in sources:
            source_data.append({
                "id": str(s.id),
                "source_reference": s.source_reference,
                "document_name": s.document_name,
                "total_chunks": s.total_chunks,
                "meta_info": s.meta_info
            })
        latest_job = db.query(CrawlJob).filter(CrawlJob.website_id == website_id).order_by(CrawlJob.created_at.desc()).first()
        job_data = None
        if latest_job:
            job_data = {
                "id": str(latest_job.id),
                "status": latest_job.status,
                "pages_discovered": latest_job.pages_discovered,
                "pages_crawled": latest_job.pages_crawled,
                "pages_failed": latest_job.pages_failed,
                "total_chunks": latest_job.total_chunks,
                "error_message": latest_job.error_message
            }
        return {"sources": source_data, "latest_job": job_data}
    finally:
        db.close()

def ask_chatbot(public_id: str, question: str):
    try:
        sess_url = f"{BACKEND_URL}/api/widget/session"
        sess_res = requests.post(sess_url, json={"public_website_id": public_id})
        if sess_res.status_code != 200:
            return {"error": f"Session failed: {sess_res.status_code} {sess_res.text}"}
        session_token = sess_res.json().get("session_token")
        
        chat_url = f"{BACKEND_URL}/api/chat/message"
        chat_res = requests.post(
            chat_url,
            json={"message": question, "session_token": session_token},
            timeout=60
        )
        if chat_res.status_code != 200:
            return {"error": f"Chat failed: {chat_res.status_code} {chat_res.text}"}
        data = chat_res.json()
        return {
            "reply": data.get("answer", ""),
            "sources": data.get("sources", [])
        }
    except Exception as e:
        return {"error": str(e)}

def inspect_extracted_chunks(website_id: str, search_terms: list):
    points = []
    offset = None
    matched = {term: [] for term in search_terms}
    try:
        while True:
            resp = qdrant_service.client.scroll(
                collection_name=COLLECTION_NAME,
                scroll_filter=models.Filter(
                    must=[models.FieldCondition(key="website_id", match=models.MatchValue(value=website_id))]
                ),
                limit=100,
                offset=offset,
                with_payload=True
            )
            batch_points, next_offset = resp
            points.extend(batch_points)
            for p in batch_points:
                payload = p.payload or {}
                content = payload.get("content", "")
                title = payload.get("title", "")
                url = payload.get("url", "")
                for term in search_terms:
                    if term.lower() in content.lower() or term.lower() in title.lower():
                        matched[term].append({
                            "id": str(p.id),
                            "url": url,
                            "title": title,
                            "snippet": content[:200]
                        })
            if not next_offset:
                break
            offset = next_offset
    except Exception as e:
        print(f"Error scrolling points for {website_id}: {e}")
    return len(points), matched

def main():
    results = {
        "baseline_counts": {},
        "crawls": {},
        "db_diagnostics": {},
        "isolation_checks": {},
        "extracted_content": {},
        "qa_results": {}
    }
    
    print("=== STEP 1: Recording Baseline Qdrant Counts ===")
    for name, data in WEBSITES.items():
        count = get_qdrant_count(data["id"])
        results["baseline_counts"][name] = count
        print(f"  {name} ({data['id']}): {count} chunks")
        
    print("\n=== STEP 2: Re-Crawling Websites Sequentially & Verifying G14 Isolation ===")
    for name, data in WEBSITES.items():
        wid = data["id"]
        print(f"\n--- Starting Crawl for {name} ({wid}) ---")
        
        # Record pre-crawl snapshot of all sites
        pre_snapshot = {n: get_qdrant_count(d["id"]) for n, d in WEBSITES.items()}
        
        trig = trigger_crawl(wid)
        print(f"  Trigger response: {trig}")
        
        status_data = poll_crawl_status(wid, timeout_sec=240)
        results["crawls"][name] = status_data
        print(f"  Final Crawl Status for {name}: {status_data.get('status')}")
        
        # Collect DB diagnostics
        db_diag = inspect_website_sources_db(wid)
        results["db_diagnostics"][name] = db_diag
        print(f"  DB Sources recorded: {len(db_diag.get('sources', []))}")
        
        # Check Qdrant point count after this crawl
        post_count = get_qdrant_count(wid)
        print(f"  {name} chunks after re-crawl: {post_count} (was {pre_snapshot[name]} immediately before)")
        
        # Isolation check: verify OTHER websites were not modified
        iso_check = {}
        for other_name, other_data in WEBSITES.items():
            if other_name == name:
                continue
            curr_other_count = get_qdrant_count(other_data["id"])
            prior_other_count = pre_snapshot[other_name]
            preserved = (curr_other_count == prior_other_count)
            iso_check[other_name] = {
                "before_crawl": prior_other_count,
                "after_crawl": curr_other_count,
                "preserved": preserved
            }
            print(f"    [Isolation check] {other_name}: {curr_other_count} chunks (was {prior_other_count}) -> {'OK (ISOLATED)' if preserved else 'LEAK/MODIFIED!'}")
        results["isolation_checks"][name] = iso_check

    print("\n=== STEP 3: Inspecting Extracted G10-G13 Content from Qdrant ===")
    search_queries = {
        "HireFlow AI": ["STAR", "Situation", "Starter", "Pro", "Enterprise", "$19", "$49", "Resume", "Interview"],
        "GitHub Analyzer": ["repositories", "insights", "metrics", "commit", "overview", "developer"],
        "StockSense": ["RSI", "MACD", "Bollinger", "Moving Average", "Limit", "Market", "NIFTY", "SENSEX"]
    }
    
    for name, data in WEBSITES.items():
        terms = search_queries.get(name, [])
        total_p, matches = inspect_extracted_chunks(data["id"], terms)
        results["extracted_content"][name] = {
            "total_points": total_p,
            "match_counts": {k: len(v) for k, v in matches.items()},
            "match_samples": {k: v[:2] for k, v in matches.items() if len(v) > 0}
        }
        print(f"  {name} Extracted Terms Summary:")
        for k, v in results["extracted_content"][name]["match_counts"].items():
            print(f"    - '{k}': {v} chunks matched")

    print("\n=== STEP 4: Chatbot End-to-End Q&A Validation on Previously Missing Content ===")
    for name, data in WEBSITES.items():
        results["qa_results"][name] = []
        print(f"\n--- Testing Q&A for {name} ---")
        for test in data["qa_tests"]:
            q = test["question"]
            topic = test["topic"]
            print(f"  Topic: {topic}\n  Q: {q}")
            ans_data = ask_chatbot(data["public_id"], q)
            reply = ans_data.get("reply", ans_data.get("error", "No reply"))
            sources = ans_data.get("sources", [])
            print(f"  Sources returned: {len(sources)}")
            print(f"  A snippet: {reply[:250]}...\n")
            results["qa_results"][name].append({
                "topic": topic,
                "question": q,
                "reply": reply,
                "sources": sources
            })

    output_path = "/app/validation_g10_g15_results.json"
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    print(f"\n=== Validation complete! Results saved to {output_path} ===")

if __name__ == "__main__":
    main()
