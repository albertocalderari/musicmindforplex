"""Retrieve dated context from BBC News and Wikimedia."""

from datetime import timedelta
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree

import requests


NEWS_URL = "https://feeds.bbci.co.uk/news/rss.xml"
EVENTS_URL = "https://api.wikimedia.org/feed/v1/wikipedia/en/onthisday/events"


def fetch_context(now):
    """Only supply dated, sourced external facts; missing feeds stay explicit."""
    context = {"date": now.strftime("%A, %d %B %Y"), "timezone": str(now.tzinfo),
               "news": [], "events": [], "unavailable": []}
    headers = {"User-Agent": "MusicMindForPlex/3.1 (daily playlist context)"}
    try:
        response = requests.get(NEWS_URL, headers=headers, timeout=15)
        response.raise_for_status()
        for item in ElementTree.fromstring(response.content).findall("./channel/item"):
            try:
                published = parsedate_to_datetime(item.findtext("pubDate", ""))
                if not timedelta(0) <= now - published <= timedelta(hours=48):
                    continue
            except (TypeError, ValueError):
                continue
            title, url = item.findtext("title"), item.findtext("link")
            if title and url:
                context["news"].append({"title": title[:400], "url": url, "source": "BBC News",
                                        "published": published.isoformat()})
            if len(context["news"]) == 10:
                break
    except (requests.RequestException, ElementTree.ParseError):
        pass
    if not context["news"]:
        context["unavailable"].append("current news")
    try:
        response = requests.get(f"{EVENTS_URL}/{now:%m/%d}", headers=headers, timeout=15)
        response.raise_for_status()
        events = response.json().get("events", [])
        for event in sorted(events, key=lambda e: e.get("year", 0), reverse=True):
            pages = event.get("pages") or []
            url = pages[0].get("content_urls", {}).get("desktop", {}).get("page") if pages else None
            if url and event.get("text") and isinstance(event.get("year"), int) and event["year"] < now.year:
                context["events"].append({"year": event["year"], "text": event["text"][:600],
                                          "url": url, "source": "Wikipedia"})
            if len(context["events"]) == 15:
                break
    except (requests.RequestException, ValueError, TypeError, AttributeError):
        pass
    if not context["events"]:
        context["unavailable"].append("historical events")
    return context
