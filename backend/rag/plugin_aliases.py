"""
Centralized Global Plugin Vocabulary, Alias, Acronym, Natural-Language,
Intent Classification & Follow-Up Context Resolution.
Strictly grounded in the verified 26-plugin XylusThemes catalog (no invented plugins).
"""
import re
from typing import Dict, List, Optional, Tuple

# Definitive 26-plugin/addon XylusThemes vocabulary catalog
PLUGIN_CATALOG: Dict[str, Dict[str, List[str]]] = {
    "WP Event Aggregator": {
        "acronyms": ["wpea", "wp ea"],
        "short_names": ["event aggregator", "wp event aggregator"],
        "natural_language": [
            "aggregate events",
            "multi-source event importer",
            "import ical events",
            "icalendar importer",
            "ics event import",
        ],
        "typos": ["wp event agregator", "event agregator", "wpea plugin"],
    },
    "Import Facebook Events": {
        "acronyms": ["ife"],
        "short_names": [
            "import facebook",
            "import facebook event",
            "import facebook events",
            "facebook event import",
            "facebook importer",
            "fb event importer",
            "fb importer",
        ],
        "natural_language": [
            "import events from facebook",
            "import facebook page events",
            "facebook events are not importing",
            "facebook events not importing",
            "sync facebook events",
        ],
        "typos": ["import facbook events", "facbook importer", "import facebok events"],
    },
    "Import Eventbrite Events": {
        "acronyms": ["iee"],
        "short_names": [
            "import eventbrite",
            "import eventbrite event",
            "import eventbrite events",
            "eventbrite import",
            "eventbrite importer",
        ],
        "natural_language": [
            "import events from eventbrite",
            "eventbrite events are not importing",
            "sync eventbrite events",
            "eventbrite organizer import",
        ],
        "typos": ["eventbright", "import eventbright", "eventbrite impoter"],
    },
    "Import Meetup Events": {
        "acronyms": ["ime"],
        "short_names": [
            "import meetup",
            "import meetup event",
            "import meetup events",
            "meetup import",
            "meetup importer",
        ],
        "natural_language": [
            "import events from meetup",
            "meetup events are not importing",
            "sync meetup events",
            "meetup group import",
        ],
        "typos": ["import metup events", "metup importer", "import meetups"],
    },
    "WP Smart Import": {
        "acronyms": ["wpsi"],
        "short_names": ["smart import", "wp smart import"],
        "natural_language": [
            "import xml to wordpress",
            "import csv to wordpress",
            "xml csv importer",
            "drag and drop xml import",
        ],
        "typos": ["wp smart impoter", "smart impoter"],
    },
    "WP Smart Import Pro": {
        "acronyms": ["wpsi pro"],
        "short_names": ["smart import pro", "wp smart import pro"],
        "natural_language": ["smart import pro addon"],
        "typos": ["wp smart impoter pro"],
    },
    "WP Bulk Delete": {
        "acronyms": ["wpbd"],
        "short_names": ["bulk delete", "wp bulk delete"],
        "natural_language": [
            "delete posts in bulk",
            "delete old events in bulk",
            "bulk delete posts",
            "bulk delete users",
            "bulk delete comments",
            "mass delete wordpress",
        ],
        "typos": ["wp bulk delet", "bulk delet"],
    },
    "Xylus Frontend Event Submission": {
        "acronyms": ["fes", "xfes"],
        "short_names": [
            "frontend event submission",
            "xylus frontend event submission",
            "front end event submission",
        ],
        "natural_language": [
            "submit events from the frontend",
            "user event submission form",
            "community event submission",
            "frontend event form",
        ],
        "typos": ["frontend event submision", "front-end event submision"],
    },
    "XT Facebook Events": {
        "acronyms": ["xtfe"],
        "short_names": ["xt facebook events", "facebookevents", "xt fb events"],
        "natural_language": [
            "display facebook events widget",
            "show facebook events feed",
        ],
        "typos": ["xt facbook events"],
    },
    "XT Feed For LinkedIn": {
        "acronyms": ["xtfl"],
        "short_names": ["linkedin feed", "feed for linkedin", "xt feed for linkedin"],
        "natural_language": [
            "auto share posts to linkedin",
            "wordpress to linkedin feed",
            "linkedin auto post",
        ],
        "typos": ["xt feed for linkdin", "linkdin feed"],
    },
    "XT Feed For LinkedIn Pro": {
        "acronyms": ["xtfl pro"],
        "short_names": ["linkedin feed pro", "xt feed for linkedin pro"],
        "natural_language": ["linkedin feed pro version"],
        "typos": ["xt feed for linkdin pro"],
    },
    "Easy Events Calendar": {
        "acronyms": ["eec"],
        "short_names": ["easy events calendar", "easy event calendar"],
        "natural_language": ["simple wordpress events calendar", "easy calendar plugin"],
        "typos": ["easy events calender", "easy event calender"],
    },
    "Event Directory": {
        "acronyms": ["ed"],
        "short_names": ["event directory", "events directory", "xylus event directory"],
        "natural_language": ["wordpress event directory plugin"],
        "typos": ["event directry", "events directry"],
    },
    "Event Schema": {
        "acronyms": ["es"],
        "short_names": ["event schema", "events schema", "schema plugin", "xylus event schema"],
        "natural_language": ["event structured data", "event json-ld schema"],
        "typos": ["event scehma", "event shema"],
    },
    "Import Listing Pro Addon": {
        "acronyms": [],
        "short_names": [
            "listing pro",
            "listpro",
            "import listing pro",
            "listing pro addon",
            "wpea listing pro",
            "import listing pro addon",
        ],
        "natural_language": ["import events into listingpro"],
        "typos": ["listingpro addon"],
    },
    "Wpea Acf Events Addon": {
        "acronyms": [],
        "short_names": ["acf addon", "acf events addon", "wpea acf", "wpea acf events addon"],
        "natural_language": ["advanced custom fields events addon"],
        "typos": ["wpea acf event addon"],
    },
    "Wpea Ticketmaster Addon": {
        "acronyms": [],
        "short_names": ["ticketmaster addon", "wpea ticketmaster", "wpea ticketmaster addon"],
        "natural_language": ["import ticketmaster events", "import events from ticketmaster"],
        "typos": ["ticket master addon"],
    },
    "Wpea Wilcity Events Addon": {
        "acronyms": [],
        "short_names": ["wilcity addon", "wilcity events addon", "wpea wilcity", "wpea wilcity events addon"],
        "natural_language": ["import events into wilcity"],
        "typos": ["wpea wildcity events addon", "wildcity addon"],
    },
    "Wpea Ait Events Addon": {
        "acronyms": [],
        "short_names": ["ait addon", "ait events addon", "wpea ait", "wpea ait events addon"],
        "natural_language": ["import events into ait directory"],
        "typos": ["ait event addon"],
    },
    "Wpea Modern Events Calendar Addon": {
        "acronyms": [],
        "short_names": [
            "mec addon",
            "modern events calendar addon",
            "wpea mec",
            "wpea modern events calendar addon",
        ],
        "natural_language": ["import events into modern events calendar"],
        "typos": ["modern events calender addon"],
    },
    "Wpea Wp Event Manager Addon": {
        "acronyms": [],
        "short_names": [
            "wp event manager addon",
            "wpea wp event manager",
            "wpea wp event manager addon",
        ],
        "natural_language": ["import events into wp event manager"],
        "typos": ["wp events manager addon"],
    },
    "Wpea Woocommerce Events Manager Addon": {
        "acronyms": [],
        "short_names": [
            "woocommerce events manager addon",
            "woo events manager addon",
            "wpea woocommerce",
            "wpea woocommerce events manager addon",
        ],
        "natural_language": ["import events into woocommerce events manager"],
        "typos": ["woocomerce events manager addon"],
    },
    "Wpea Events Calendar Wd Addon": {
        "acronyms": [],
        "short_names": [
            "events calendar wd addon",
            "wpea events calendar wd",
            "wpea events calendar wd addon",
        ],
        "natural_language": ["import events into events calendar wd"],
        "typos": ["events calender wd addon"],
    },
    "Wpea Eventchamp Addon": {
        "acronyms": [],
        "short_names": ["eventchamp addon", "wpea eventchamp", "wpea eventchamp addon"],
        "natural_language": ["import events into eventchamp"],
        "typos": ["event champ addon"],
    },
    "Wpea Listeo Addon": {
        "acronyms": [],
        "short_names": ["listeo addon", "wpea listeo", "wpea listeo addon"],
        "natural_language": ["import events into listeo"],
        "typos": ["wpea listieo addon", "listieo addon"],
    },
    "Wpea My Listing Addon": {
        "acronyms": [],
        "short_names": ["my listing", "my listing addon", "wpea my listing", "wpea my listing addon"],
        "natural_language": ["import events into mylisting"],
        "typos": ["mylisting addon"],
    },
    "Wpea Meup Events Addon": {
        "acronyms": [],
        "short_names": ["meup addon", "meup events addon", "wpea meup", "wpea meup events addon"],
        "natural_language": ["import events into meup"],
        "typos": ["wpea meup event list addon"],
    },
    "Wpea Geodirectory Events Addon": {
        "acronyms": [],
        "short_names": [
            "geodirectory addon",
            "geodirectory events addon",
            "wpea geodirectory",
            "wpea geodirectory events addon",
        ],
        "natural_language": ["import events into geodirectory"],
        "typos": ["geo directory addon"],
    },
}

# Compile flat alias map (including compact no-space forms for every catalog entry)
PLUGIN_NAME_ALIASES: Dict[str, str] = {}
for _canonical, _vocab in PLUGIN_CATALOG.items():
    _c_low = _canonical.lower()
    PLUGIN_NAME_ALIASES[_c_low] = _canonical
    _compact = re.sub(r"[^a-z0-9]+", "", _c_low)
    if len(_compact) >= 6:
        PLUGIN_NAME_ALIASES[_compact] = _canonical
    for _bucket in ("acronyms", "short_names", "natural_language", "typos"):
        for _term in _vocab.get(_bucket, []):
            PLUGIN_NAME_ALIASES[_term.lower()] = _canonical


def normalize_plugin_query(text: str) -> str:
    """
    Normalize query text for resilient plugin matching:
    - Lowercase
    - Replace hyphens/underscores with spaces (e.g. import-facebook-events -> import facebook events)
    - Strip repeated punctuation (e.g. ife?? -> ife)
    - Collapse extra whitespace
    """
    s = (text or "").strip().lower()
    if not s:
        return ""
    s = re.sub(r"[-_]+", " ", s)
    s = re.sub(r"[?!.,;:]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s

# Ambiguous short terms that map to multiple confirmed catalog plugins
AMBIGUOUS_PLUGIN_TERMS: Dict[str, List[str]] = {
    "facebook plugin": ["Import Facebook Events", "XT Facebook Events"],
    "fb plugin": ["Import Facebook Events", "XT Facebook Events"],
    "facebook events": ["Import Facebook Events", "XT Facebook Events"],
    "event import": ["WP Event Aggregator", "Import Eventbrite Events", "Import Facebook Events", "Import Meetup Events"],
    "event importer": ["WP Event Aggregator", "Import Eventbrite Events", "Import Facebook Events", "Import Meetup Events"],
}

# Natural-language regex patterns for common user phrasings
_NL_PLUGIN_PATTERNS: List[Tuple[str, str]] = [
    (r"\bfacebook\b.*\b(?:import(?:ing|er|ed)?|sync(?:ing|hroniz\w*)?)\b|\b(?:import(?:ing|er|ed)?|sync(?:ing|hroniz\w*)?)\b.*\bfacebook\b", "Import Facebook Events"),
    (r"\beventbrite\b.*\b(?:import(?:ing|er|ed)?|sync(?:ing|hroniz\w*)?)\b|\b(?:import(?:ing|er|ed)?|sync(?:ing|hroniz\w*)?)\b.*\beventbrite\b", "Import Eventbrite Events"),
    (r"\bmeetup\b.*\b(?:import(?:ing|er|ed)?|sync(?:ing|hroniz\w*)?)\b|\b(?:import(?:ing|er|ed)?|sync(?:ing|hroniz\w*)?)\b.*\bmeetup\b", "Import Meetup Events"),
    (r"\bdelete\b.*\bin\s+bulk\b|\bbulk\s+delet\w*\b", "WP Bulk Delete"),
    (r"\bsubmit\s+events?\b.*\bfront[\s-]?end\b|\bfront[\s-]?end\b.*\bevent\s+submi\w*\b", "Xylus Frontend Event Submission"),
]


def canonicalize_plugin_name(plugin_name: str) -> str:
    """Return the canonical plugin name if an alias matches; otherwise return trimmed input."""
    cleaned = (plugin_name or "").strip()
    if not cleaned:
        return ""
    norm = normalize_plugin_query(cleaned)
    return PLUGIN_NAME_ALIASES.get(cleaned.lower()) or PLUGIN_NAME_ALIASES.get(norm, cleaned)


def classify_query_intent(query: str) -> str:
    """
    Deterministic intent classifier for XylusThemes plugin support queries.
    Returns one of: plugin_identification, plugin_features, installation,
    configuration, troubleshooting, integration, licensing, general_xylus, ambiguous.
    """
    q = (query or "").strip().lower()
    if not q:
        return "ambiguous"
    if re.search(r"\b(?:what is|what's|whats|define|tell me about)\b", q):
        return "plugin_identification"
    if re.search(r"\b(?:what does|features|capabilities|support|can it)\b", q):
        return "plugin_features"
    if re.search(r"\b(?:license|licence|pricing|renewal|pro version|upgrade)\b", q):
        return "licensing"
    if re.search(r"\b(?:install|activate|upload zip|download)\b", q):
        return "installation"
    if re.search(r"\b(?:configur\w*|settings?|setup|set up|connect|api key|token|field mapping|enable|disable|assign)\b", q):
        return "configuration"
    if re.search(r"\b(?:not working|error|fail|issue|problem|broken|not importing|not sync|troubleshoot|fix)\b", q):
        return "troubleshooting"
    if re.search(r"\b(?:shortcode|integrat|compatible|addon|add-on|calendar)\b", q):
        return "integration"
    if re.search(r"\b(?:license|licence|pricing|renewal|pro version|upgrade)\b", q):
        return "licensing"
    if re.search(r"\b(?:xylusthemes|which plugins|what plugins)\b", q):
        return "general_xylus"
    return "ambiguous"


def expand_query_with_canonical_aliases(query_lower: str) -> str:
    """
    Expand known plugin acronyms, short forms, natural-language phrases, and typos
    in query_lower using word-boundary matching so short acronyms (e.g. 'ife', 'ed', 'es')
    do not match inside unrelated words (e.g. 'life', 'used', 'yes').
    """
    q = (query_lower or "").lower()
    q_norm = normalize_plugin_query(q)
    additions: List[str] = []

    # Check natural-language patterns first
    for pat, canonical in _NL_PLUGIN_PATTERNS:
        if (re.search(pat, q) or re.search(pat, q_norm)) and canonical.lower() not in q_norm and canonical.lower() not in additions:
            additions.append(canonical.lower())

    # Match longer aliases first so specific Pro/Addon variants take precedence
    for alias in sorted(PLUGIN_NAME_ALIASES.keys(), key=len, reverse=True):
        canonical = PLUGIN_NAME_ALIASES[alias]
        pattern = r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])"
        if (re.search(pattern, q) or re.search(pattern, q_norm)) and canonical.lower() not in q_norm:
            if canonical.lower() not in additions:
                additions.append(canonical.lower())

    if additions:
        return q + " " + " ".join(additions)
    return q


def _extract_plugins_from_history(conversation_history: Optional[List[Dict[str, str]]]) -> List[str]:
    """Scan recent conversation turns (newest first) for any explicitly mentioned catalog plugin."""
    if not conversation_history:
        return []
    found: List[str] = []
    for msg in reversed(conversation_history[-6:]):
        text = (msg.get("content") or "").lower()
        for alias in sorted(PLUGIN_NAME_ALIASES.keys(), key=len, reverse=True):
            canonical = PLUGIN_NAME_ALIASES[alias]
            pattern = r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])"
            if re.search(pattern, text):
                if canonical not in found:
                    found.append(canonical)
                break
        if found:
            break
    return found


def resolve_plugin_reference(
    query: str,
    conversation_history: Optional[List[Dict[str, str]]] = None,
) -> Dict[str, object]:
    """
    Resolve plugin references from query + conversation history.
    Returns:
      - resolved_plugins: List[str] (canonical plugin names matched)
      - ambiguous_candidates: List[str] (non-empty only if ambiguous and unresolved by history)
    """
    q_lower = (query or "").strip().lower()
    q_norm = normalize_plugin_query(q_lower)
    resolved: List[str] = []

    # 1. Check natural-language patterns (e.g. "facebook events are not importing")
    for pat, canonical in _NL_PLUGIN_PATTERNS:
        if (re.search(pat, q_lower) or re.search(pat, q_norm)) and canonical not in resolved:
            resolved.append(canonical)

    # 2. Check exact alias/acronym/short-name/typo matches (longest first)
    for alias in sorted(PLUGIN_NAME_ALIASES.keys(), key=len, reverse=True):
        canonical = PLUGIN_NAME_ALIASES[alias]
        pattern = r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])"
        if re.search(pattern, q_lower) or re.search(pattern, q_norm):
            if canonical not in resolved:
                resolved.append(canonical)

    if resolved:
        return {"resolved_plugins": resolved, "ambiguous_candidates": []}

    # 3. Check ambiguous terms and try to disambiguate via recent conversation history
    for term, candidates in AMBIGUOUS_PLUGIN_TERMS.items():
        if term in q_lower:
            hist_text = " ".join(
                (m.get("content") or "").lower() for m in (conversation_history or [])[-6:]
            )
            matched_from_hist = [c for c in candidates if c.lower() in hist_text]
            if len(matched_from_hist) == 1:
                return {"resolved_plugins": matched_from_hist, "ambiguous_candidates": []}
            return {"resolved_plugins": [], "ambiguous_candidates": candidates}

    # 4. Pronoun follow-up fallback (e.g., "how do I configure it?")
    if conversation_history and re.search(r"\b(?:it|its|this plugin|the plugin|that plugin)\b", q_lower):
        hist_plugins = _extract_plugins_from_history(conversation_history)
        if hist_plugins:
            return {"resolved_plugins": hist_plugins, "ambiguous_candidates": []}

    return {"resolved_plugins": [], "ambiguous_candidates": []}


def merge_followup_context(
    user_question: str,
    conversation_history: Optional[List[Dict[str, str]]] = None,
) -> str:
    """
    Deterministic follow-up context merger.
    Handles both:
      1. Clarification replies (User: 'Plugin is not working.' -> Assistant: 'Which plugin?' -> User: 'Import Eventbrite event.')
      2. Pronoun follow-ups (User: 'what is ife?' -> Assistant: 'Import Facebook Events...' -> User: 'how do I configure it?')
    """
    q = (user_question or "").strip()
    if not q:
        return q

    expanded_q = expand_query_with_canonical_aliases(q)
    if not conversation_history:
        return expanded_q if expanded_q != q.lower() else q

    # Find last assistant message and last user message
    last_assistant = ""
    last_user = ""
    for msg in reversed(conversation_history[-6:]):
        role = (msg.get("role") or "").lower()
        content = (msg.get("content") or "").strip()
        if role == "assistant" and not last_assistant:
            last_assistant = content
        elif role == "user" and not last_user:
            last_user = content
        if last_assistant and last_user:
            break

    # Case 1: Clarification reply
    assistant_asked_clarification = "?" in last_assistant
    is_short_reply = len(q.split()) <= 8
    if assistant_asked_clarification and is_short_reply and last_user:
        combined = f"{last_user} — {q}"
        resolved_combined = resolve_plugin_reference(combined, conversation_history).get("resolved_plugins", [])
        if resolved_combined:
            extras = [p for p in resolved_combined if p.lower() not in combined.lower()]
            if extras:
                return f"{combined} ({', '.join(extras)})"
        return combined

    # Case 2: Pronoun follow-up referencing an already-discussed plugin ("how do I configure it?")
    if re.search(r"\b(?:it|its|this plugin|the plugin|that plugin)\b", q.lower()):
        hist_plugins = _extract_plugins_from_history(conversation_history)
        if hist_plugins:
            plugin_str = " ".join(hist_plugins)
            if plugin_str.lower() not in expanded_q:
                return f"{q} ({plugin_str})"

    return expanded_q if expanded_q != q.lower() else q
