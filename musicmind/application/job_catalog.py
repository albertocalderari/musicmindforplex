"""Supported job names, inputs and Full Sync dependencies."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

MODULES = {
    "plex_history.py": "musicmind.plex.history",
    "ingest.py": "musicmind.application.ingest",
    "sync.py": "musicmind.lastfm.sync",
    "gaps.py": "musicmind.lastfm.gaps",
    "tag_tracks.py": "musicmind.plex.tag_tracks",
    "listening_context.py": "musicmind.analysis.listening_context",
    "synapse_analyze.py": "musicmind.analysis.synapse_analyze",
    "fingerprint_tracks.py": "musicmind.analysis.fingerprint_tracks",
    "copy_forward_analysis.py": "musicmind.analysis.copy_forward_analysis",
    "dedup_report.py": "musicmind.analysis.dedup_report",
    "va_resolve.py": "musicmind.enrichment.va_resolve",
    "resolve_recording_mbids.py": "musicmind.enrichment.resolve_recording_mbids",
    "mb_enrich_artists.py": "musicmind.enrichment.mb_enrich_artists",
    "enrich_artists.py": "musicmind.enrichment.enrich_artists",
    "enrich_compilations.py": "musicmind.enrichment.enrich_compilations",
    "resync_item.py": "musicmind.application.resync_item",
}

COMMANDS = {
    "plex_history": "plex_history.py",
    "ingest": "ingest.py",
    "lastfm": "sync.py",
    "tagger": "tag_tracks.py",
    "context": "listening_context.py",
    "mbenrich": "mb_enrich_artists.py",
    "aienrich": "enrich_artists.py",
    "gaps": "gaps.py",
    "fingerprint": "fingerprint_tracks.py",
    "copyforward": "copy_forward_analysis.py",
    "dedup": "dedup_report.py",
    "varesolve": "va_resolve.py",
    "recordingmbid": "resolve_recording_mbids.py",
    "synapse": "synapse_analyze.py",
}
TEST_COMMANDS = {
    "mb_dry_run": ("mbenrich", ["--test", "--limit", "3"]),
    "mb_limited_run": ("mbenrich", ["--limit", "1"]),
    "ai_dry_run": ("aienrich", ["--test", "--limit", "3"]),
    "ai_limited_run": ("aienrich", ["--limit", "1"]),
}
GROUP_COMMANDS = {
    "group_library": ("ingest", "plex_history", "lastfm"),
    "group_enrichment": ("mbenrich", "aienrich", "tagger", "context", "recordingmbid"),
    "group_analysis": ("gaps", "fingerprint", "copyforward"),
    "group_maintenance": ("dedup", "varesolve"),
}
STAGES = {
    "plex_scan": ("Scanning Plex library", "plex_scan", ()),
    "ingest": ("Syncing Plex library", "ingest", ("plex_scan",)),
    "fingerprint": ("Fingerprinting new tracks", "fingerprint", ("ingest",)),
    "copy_forward": ("Copying prior analysis", "copyforward", ("fingerprint",)),
    "va_resolve": ("Resolving compilation artists", "varesolve", ("ingest",)),
    "enrich_compilations": ("Enriching compilations", "enrich_compilations", ("va_resolve",)),
    "recording_mbids": ("Resolving recording IDs", "recordingmbid", ("copy_forward",)),
    "lastfm": ("Syncing Last.fm", "lastfm", ("enrich_compilations",)),
    "mb_enrich": ("Enriching artists with MusicBrainz", "mbenrich", ("enrich_compilations",)),
    "ai_enrich": ("Enriching artists with AI", "aienrich", ("mb_enrich",)),
    "tag_tracks": ("Tagging tracks", "tagger", ("enrich_compilations",)),
    "synapse": ("Analyzing audio", "synapse", ("copy_forward",)),
}
ALIASES = {
    "synapse_full": "synapse", "synapse_limited": "synapse",
    "synapse_count": "synapse", "synapse_estimate": "synapse",
    **{name: target for name, (target, _) in TEST_COMMANDS.items()},
}
NAMES = {*COMMANDS, *GROUP_COMMANDS, *ALIASES, "fullsync", "resync", "for_you", "for_you_refresh"}


def group_tasks(name, settings):
    return tuple(
        task for task in GROUP_COMMANDS[name]
        if task != "lastfm" or (settings.LASTFM_SYNC_ENABLED and settings.LASTFM_KEY)
    )


def conflict_keys(name):
    if name in GROUP_COMMANDS:
        # Settings may enable an optional member between reservation and pod startup.
        return {name, *GROUP_COMMANDS[name]}
    if name == "fullsync":
        return {name, "plex_history", *(task for _, task, _ in STAGES.values())}
    if name in {"for_you", "for_you_refresh"}:
        return {"for_you", "plex_history"}
    return {ALIASES.get(name, name)}


def schedule_windows(settings, now):
    hour = int(now // 3600) * 3600
    windows = {}
    if settings.PLEX_URL and settings.PLEX_TOKEN:
        if settings.FOR_YOU_ENABLED:
            local = datetime.fromtimestamp(now, ZoneInfo(settings.FOR_YOU_TIMEZONE))
            midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
            hour_of_day, minute = map(int, settings.FOR_YOU_TIME.split(":"))
            due = midnight.replace(hour=hour_of_day, minute=minute, fold=0)
            if now >= due.timestamp():
                windows["for_you"] = (local.date().isoformat(), midnight.timestamp(),
                                      (midnight + timedelta(days=1)).timestamp(), 300)
        windows["plex_history"] = (str(hour), hour, hour + 3600, None)
    if (settings.LASTFM_SYNC_ENABLED and settings.LASTFM_HOURLY_ENABLED
            and settings.LASTFM_KEY and settings.LASTFM_USER):
        windows["lastfm"] = (str(hour), hour, hour + 3600, 300)
    return windows


def validate(name, args):
    if name not in NAMES:
        raise ValueError("Unknown job")
    args = list(args or [])
    if not all(isinstance(value, str) for value in args):
        raise ValueError("Invalid job arguments")
    if name == "synapse_limited":
        if len(args) != 1 or not args[0].isascii() or not args[0].isdecimal() or not 1 <= int(args[0]) <= 500:
            raise ValueError("Limit must be between 1 and 500")
    elif name == "resync":
        if len(args) not in (2, 3) or not all(v.strip() for v in args[:2]) or args[2:] not in ([], ["--run"]):
            raise ValueError("Artist and album are required")
    elif args:
        raise ValueError("Unexpected job arguments")
    return args
