import json
import urllib.request

def inspect_qdrant():
    url = "http://localhost:6335/collections/chatbot_documents/points/scroll"
    payload = {
        "limit": 20,
        "with_payload": True,
        "with_vector": False,
        "filter": {
            "must": [
                {"key": "website_id", "match": {"value": "0969930f-854e-4238-9648-08241c465935"}}
            ]
        }
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req) as resp:
        res = json.loads(resp.read().decode("utf-8"))
        points = res["result"]["points"]
        print(f"Total points found for 0969930f-854e-4238-9648-08241c465935: {len(points)}")
        for i, pt in enumerate(points):
            payload = pt.get("payload", {})
            doc = payload.get("document_name")
            idx = payload.get("chunk_index")
            content = payload.get("content", "")
            print(f"\n--- Point {i+1} | {doc} | chunk {idx} ---")
            print(content[:300])

if __name__ == "__main__":
    inspect_qdrant()
