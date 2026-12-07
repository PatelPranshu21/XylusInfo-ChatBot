import httpx
import re
from urllib.parse import urljoin
from backend.ingestion.crawler import is_ssrf_safe_url

target_scripts = ['http://host.docker.internal:5173/src/main.jsx']
seen = set(target_scripts)
queue = list(target_scripts)
extracted = []
while queue and len(seen) < 100:
    s_url = queue.pop(0)
    resp = httpx.get(s_url)
    sub_imports = re.findall(r'from\s+["\'](\./[^"\']+|\.\./[^"\']+|/src/[^"\']+)["\']', resp.text)
    for sub in sub_imports:
        if any(ign in sub for ign in ('node_modules', '@vite', '@react-refresh', '.css')):
            continue
        sub_full = urljoin(s_url, sub)
        if not re.search(r'\.(jsx|js|tsx|ts)$', sub_full):
            sub_full += '.jsx'
        if sub_full not in seen:
            seen.add(sub_full)
            queue.append(sub_full)
    # extract ui_strings
    ui_strings = re.findall(r'(?:name|label|title|children|heading|description|sentiment)\s*:\s*["\']([A-Za-z0-9\s,\.\?!:;\-\(\)\'/]{3,80})["\']', resp.text)
    for s in ui_strings:
        if s not in extracted:
            extracted.append(s)

print('Total visited scripts:', len(seen))
print('Total extracted sentences:', len(extracted))
matches = [s for s in extracted if any(k in s.lower() for k in ('rsi', 'macd', 'ema', 'indicator', 'moving', 'oscillator', 'vwap'))]
print('Indicator matches in extracted:', matches)
if matches:
    print('First match index:', extracted.index(matches[0]))
    print('Last match index:', extracted.index(matches[-1]))
