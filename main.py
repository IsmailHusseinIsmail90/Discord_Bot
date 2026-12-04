"""
Discord bot — music + adhan.

Install (run once):
    pip install "discord.py[voice]" "yt-dlp[default]" python-dotenv requests

YouTube cookies (required on server IPs):
    Export cookies.txt from a browser logged into YouTube using the
    "Get cookies.txt LOCALLY" Chrome/Firefox extension, place the file
    next to this script and restart the bot.

Adhan notifications:
    Create a Discord role named exactly "Prayer" on your server.
    Members with that role will be pinged at each prayer time in #general.
    If the role does not exist the bot falls back to a plain text notification.

Commands (prefix ! or slash /):
    play <URL or search>  — play or queue a track
    pause / resume / skip / stop
    queue                 — show the queue
    nowplaying            — show the current track
    volume [0-200]        — get or set volume (takes effect on next track)
    shuffle               — randomise the queue
    loop [off|track|queue]— set loop mode
    clearqueue            — empty the queue without stopping playback
    inspire               — random motivational quote
    cookies               — check YouTube cookies status
    help                  — show this list
"""

from __future__ import annotations

import asyncio
import collections
import datetime
import json
import os
import random
import re
import shlex
import subprocess
import sys
import threading
from enum import Enum
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import discord
import requests
from discord import app_commands
from discord.ext import commands, tasks
from discord.ext.commands import CommandNotFound
from dotenv import load_dotenv


# ┌─────────────────────────────────────────────────────────────────────────────┐
# │  Bot                                                                        │
# └─────────────────────────────────────────────────────────────────────────────┘

intents = discord.Intents.default()
intents.message_content = True
intents.voice_states    = True

bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)


# ┌─────────────────────────────────────────────────────────────────────────────┐
# │  Constants                                                                  │
# └─────────────────────────────────────────────────────────────────────────────┘

CAIRO_TZ      = ZoneInfo("Africa/Cairo")
BASE_DIR      = os.path.dirname(os.path.abspath(__file__))
ADHAN_FILE    = os.path.join(BASE_DIR, "الأذان المكي.mp3")
HAYAT_FILE    = os.path.join(BASE_DIR, "hayat.mp3")
SOUNDS_DIR    = os.path.join(BASE_DIR, "sounds")
COOKIES_FILE  = os.path.join(BASE_DIR, "cookies.txt")
SETTINGS_FILE = os.path.join(BASE_DIR, "guild_settings.json")

AUDIO_EXTENSIONS    = (".mp3", ".wav", ".ogg", ".m4a", ".opus")
MAX_PLAYLIST_TRACKS = 30

ADHAN_TIMEOUT      = 600       # seconds before adhan playback wait is force-aborted
IDLE_TIMEOUT       = 300       # seconds of empty-channel silence before auto-disconnect
HAYAT_TIMEOUT      = 120       # seconds before hayat playback wait is force-aborted
HAYAT_MIN_DELAY    = 2.0       # seconds to wait after joining before playing hayat.mp3
HAYAT_MAX_DELAY    = 4.0
HAYAT_MIN_INTERVAL = 20 * 60   # minimum seconds between automatic hayat drop-ins
HAYAT_MAX_INTERVAL = 2 * 3600  # maximum seconds to wait while voice is occupied
HAYAT_MAX_PER_DAY  = 16        # maximum automatic drop-ins per Cairo day per guild

PRAYER_NAMES  = ("Fajr", "Dhuhr", "Asr", "Maghrib", "Isha")
PRAYER_ARABIC = {
    "Fajr":    "🌅 الفجر",
    "Dhuhr":   "☀️ الظهر",
    "Asr":     "🌤️ العصر",
    "Maghrib": "🌇 المغرب",
    "Isha":    "🌙 العشاء",
}

# Name of the Discord role to ping at prayer time.
# Create this role on your server; members subscribe to receive adhan pings.
PRAYER_ROLE_NAME         = "Prayer"
DEFAULT_ADHAN_GOV        = "Cairo"
DEFAULT_ADHAN_CHANNEL_ID = 1577650242525073601

SUPPORTED_GAMES: dict[str, str] = {
    "fortnite": "Fortnite",
    "steam":    "Steam",
}

# All 27 Egyptian governorates: key -> (English name, Arabic name, lat, lon)
EGYPT_GOVERNORATES: dict[str, tuple[str, str, float, float]] = {
    "Cairo":          ("Cairo",          "القاهرة",       30.0444, 31.2357),
    "Giza":           ("Giza",           "الجيزة",        30.0131, 31.2089),
    "Alexandria":     ("Alexandria",     "الإسكندرية",    31.2001, 29.9187),
    "Qalyubia":       ("Qalyubia",       "القليوبية",     30.4591, 31.1786),
    "Dakahlia":       ("Dakahlia",       "الدقهلية",      31.0409, 31.3785),
    "Sharqia":        ("Sharqia",        "الشرقية",       30.5877, 31.5020),
    "Gharbia":        ("Gharbia",        "الغربية",       30.7865, 31.0004),
    "Monufia":        ("Monufia",        "المنوفية",      30.5503, 31.0106),
    "Beheira":        ("Beheira",        "البحيرة",       31.0341, 30.4682),
    "Kafr El Sheikh": ("Kafr El Sheikh", "كفر الشيخ",     31.1107, 30.9388),
    "Damietta":       ("Damietta",       "دمياط",         31.4175, 31.8144),
    "Port Said":      ("Port Said",      "بورسعيد",       31.2653, 32.3019),
    "Ismailia":       ("Ismailia",       "الإسماعيلية",   30.5965, 32.2715),
    "Suez":           ("Suez",           "السويس",        29.9668, 32.5498),
    "Fayoum":         ("Fayoum",         "الفيوم",        29.3084, 30.8428),
    "Beni Suef":      ("Beni Suef",      "بني سويف",      29.0661, 31.0994),
    "Minya":          ("Minya",          "المنيا",        28.0871, 30.7618),
    "Asyut":          ("Asyut",          "أسيوط",         27.1783, 31.1859),
    "Sohag":          ("Sohag",          "سوهاج",         26.5591, 31.6957),
    "Qena":           ("Qena",           "قنا",           26.1551, 32.7160),
    "Luxor":          ("Luxor",          "الأقصر",        25.6872, 32.6396),
    "Aswan":          ("Aswan",          "أسوان",         24.0889, 32.8998),
    "Red Sea":        ("Red Sea",        "البحر الأحمر",  27.2579, 33.8116),
    "New Valley":     ("New Valley",     "الوادي الجديد", 25.4390, 30.5586),
    "Matrouh":        ("Matrouh",        "مطروح",         31.3543, 27.2373),
    "North Sinai":    ("North Sinai",    "شمال سيناء",    31.1316, 33.7984),
    "South Sinai":    ("South Sinai",    "جنوب سيناء",    28.2417, 33.6222),
}


# ┌─────────────────────────────────────────────────────────────────────────────┐
# │  Enums                                                                      │
# └─────────────────────────────────────────────────────────────────────────────┘

class LoopMode(Enum):
    OFF   = "off"
    TRACK = "track"
    QUEUE = "queue"


# ┌─────────────────────────────────────────────────────────────────────────────┐
# │  Per-guild state                                                            │
# └─────────────────────────────────────────────────────────────────────────────┘

class GuildState:
    """All mutable playback state for one Discord guild."""

    def __init__(
        self,
        adhan_gov:        str        = DEFAULT_ADHAN_GOV,
        adhan_channel_id: int | None = None,
        adhan_enabled:    bool       = True,
        hayat_enabled:    bool       = True,
    ) -> None:
        self.lock:             asyncio.Lock             = asyncio.Lock()
        self.queue:            collections.deque[dict]  = collections.deque()
        self.now_playing:      dict | None              = None   # {"url": ..., "title": ...}
        self.volume:           float                    = 1.0    # 0.0 – 2.0
        self.loop_mode:        LoopMode                 = LoopMode.OFF
        self.idle_since:       datetime.datetime | None = None
        self.track_gen:        int                      = 0      # invalidated on stop/interrupt
        self.player_message:   discord.Message | None   = None
        self.player_view:      discord.ui.View | None   = None
        self.adhan_gov:        str                      = adhan_gov
        self.adhan_channel_id: int | None               = adhan_channel_id
        self.adhan_enabled:    bool                     = adhan_enabled
        self.last_adhan_key:   str                      = ""     # "<DD-MM-YYYY>:<prayer>"
        self.adhan_playing:    bool                     = False
        self.hayat_playing:    bool                     = False
        self.hayat_enabled:    bool                     = hayat_enabled
        self.hayat_date:       str                      = ""     # "DD-MM-YYYY" (Cairo)
        self.hayat_count:      int                      = 0
        self.next_hayat_at:    datetime.datetime | None = None   # Cairo-tz timestamp


def _load_guild_settings() -> dict[str, dict]:
    """Load persisted per-guild settings from SETTINGS_FILE."""
    if not os.path.isfile(SETTINGS_FILE):
        return {}
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        print(f"[Settings] Could not load {SETTINGS_FILE}: {exc}")
        return {}


def _save_guild_settings() -> None:
    """Persist per-guild settings to SETTINGS_FILE."""
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(_persisted_settings, f, ensure_ascii=False, indent=2)
    except Exception as exc:
        print(f"[Settings] Could not save {SETTINGS_FILE}: {exc}")


_persisted_settings: dict[str, dict] = _load_guild_settings()
_state: dict[int, GuildState] = {}

def _gs(guild_id: int) -> GuildState:
    """Return (or lazily create) the GuildState for the given guild ID."""
    if guild_id not in _state:
        saved = _persisted_settings.get(str(guild_id), {})
        gov = saved.get("adhan_gov", DEFAULT_ADHAN_GOV)
        if gov not in EGYPT_GOVERNORATES:
            gov = DEFAULT_ADHAN_GOV
        raw_ch = saved.get("adhan_channel_id")
        adhan_channel_id = raw_ch if isinstance(raw_ch, int) else None
        adhan_enabled = bool(saved.get("adhan_enabled", True))
        hayat_enabled = bool(saved.get("hayat_enabled", True))
        _state[guild_id] = GuildState(
            adhan_gov=gov,
            adhan_channel_id=adhan_channel_id,
            adhan_enabled=adhan_enabled,
            hayat_enabled=hayat_enabled,
        )
    return _state[guild_id]


# ┌─────────────────────────────────────────────────────────────────────────────┐
# │  Caches                                                                     │
# └─────────────────────────────────────────────────────────────────────────────┘

_prayer_cache: dict[str, dict] = {}   # gov -> {"date": "DD-MM-YYYY", "times": {name: "HH:MM"}}
_http: requests.Session = requests.Session()
_sound_files_cache: tuple[float | None, bool, list[str]] | None = None
_startup_done: bool = False


# ┌─────────────────────────────────────────────────────────────────────────────┐
# │  Pure helpers                                                               │
# └─────────────────────────────────────────────────────────────────────────────┘

def _cookies_ok() -> bool:
    """Return True if a non-empty cookies.txt file exists next to the script."""
    return os.path.isfile(COOKIES_FILE) and os.path.getsize(COOKIES_FILE) > 0


def _cairo_today() -> str:
    """Current date in Cairo as 'DD-MM-YYYY'."""
    return datetime.datetime.now(tz=CAIRO_TZ).strftime("%d-%m-%Y")


def _cairo_hhmm() -> str:
    """Current time in Cairo as 'HH:MM' (matches AlAdhan API format)."""
    return datetime.datetime.now(tz=CAIRO_TZ).strftime("%H:%M")


def _occupied_voice_channels(guild: discord.Guild) -> list[discord.VoiceChannel]:
    """Return voice channels in the guild that currently have at least one human."""
    return [ch for ch in guild.voice_channels if any(not m.bot for m in ch.members)]


def _guild_text_channel(guild: discord.Guild) -> discord.TextChannel | None:
    """Return the guild's configured Adhan text channel, default channel, or any writable one."""
    st = _gs(guild.id)
    for ch_id in (st.adhan_channel_id, DEFAULT_ADHAN_CHANNEL_ID):
        if ch_id:
            ch = guild.get_channel(ch_id)
            if isinstance(ch, discord.TextChannel) and ch.permissions_for(guild.me).send_messages:
                return ch
    return (
        discord.utils.get(guild.text_channels, name="🖐general")
        or discord.utils.get(guild.text_channels, name="عام")
        or next(
            (ch for ch in guild.text_channels
             if ch.permissions_for(guild.me).send_messages),
            None,
        )
    )


def _is_url(text: str) -> bool:
    return bool(re.match(r"https?://", text.strip()))


def _is_playlist_url(text: str) -> bool:
    """
    Return True if `text` is a playlist URL (including watch?v=...&list=PL...,
    but skipping auto-generated &list=RD... YouTube Mixes on watch links).
    """
    if not _is_url(text):
        return False
    parsed = urlparse(text.strip())
    qs = parse_qs(parsed.query)
    if "list" not in qs:
        return False
    if "/playlist" in parsed.path.lower() or "v" not in qs:
        return True
    list_id = qs["list"][0]
    return not list_id.startswith("RD")


def _hayat_sound_files() -> list[str]:
    """Return all available sound files (hayat.mp3 plus any audio in sounds/), cached by mtime."""
    global _sound_files_cache
    hayat_exists = os.path.isfile(HAYAT_FILE)
    try:
        dir_mtime = os.path.getmtime(SOUNDS_DIR)
    except OSError:
        dir_mtime = None

    if _sound_files_cache and _sound_files_cache[0] == dir_mtime and _sound_files_cache[1] == hayat_exists:
        return _sound_files_cache[2]

    files: list[str] = []
    if hayat_exists:
        files.append(HAYAT_FILE)
    if dir_mtime is not None:
        for name in sorted(os.listdir(SOUNDS_DIR)):
            if name.lower().endswith(AUDIO_EXTENSIONS):
                full = os.path.join(SOUNDS_DIR, name)
                if os.path.isfile(full):
                    files.append(full)
    _sound_files_cache = (dir_mtime, hayat_exists, files)
    return files


def _sfx_entries() -> list[tuple[str, str]]:
    """Return [(filename, full_path)] for all sounds (hayat.mp3 + sounds/)."""
    seen: set[str] = set()
    entries: list[tuple[str, str]] = []
    for path in _hayat_sound_files():
        name = os.path.basename(path)
        key = name.casefold()
        if key not in seen:
            seen.add(key)
            entries.append((name, path))
    return entries


def _resolve_sfx(query: str) -> tuple[str, str] | None:
    """Resolve a sound name by exact filename, stem, or substring match."""
    q = query.strip().casefold()
    if not q:
        return None
    entries = _sfx_entries()
    for name, path in entries:
        stem = os.path.splitext(name)[0].casefold()
        if q in (name.casefold(), stem):
            return name, path
    for name, path in entries:
        if q in name.casefold():
            return name, path
    return None


def _clean_song_title(title: str) -> str:
    """Strip common YouTube noise tags from a track title for lyrics lookup."""
    cleaned = re.sub(
        r"[\(\[][^)\]]*(official|lyrics?|audio|video|remaster|hd|4k|mv|visualizer|live|feat\.?|ft\.?)[^)\]]*[\)\]]",
        "",
        title,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s*\|.*$", "", cleaned)
    return re.sub(r"\s{2,}", " ", cleaned).strip() or title.strip()


def _fetch_lyrics(query: str) -> tuple[str | None, str | None, str | None]:
    """Query lrclib.net for lyrics; returns (track, artist, lyrics) or (None, None, None)."""
    resp = _http.get(
        "https://lrclib.net/api/search",
        params={"q": _clean_song_title(query)},
        timeout=10,
    )
    resp.raise_for_status()
    results = resp.json()
    if not isinstance(results, list):
        return None, None, None

    for item in results:
        plain = (item.get("plainLyrics") or "").strip()
        if not plain and item.get("syncedLyrics"):
            plain = re.sub(r"\[\d{1,2}:\d{2}(?:\.\d+)?\]\s*", "", item["syncedLyrics"]).strip()
        if plain:
            return item.get("trackName") or query, item.get("artistName") or "", plain
    return None, None, None


def _get_favorites(guild_id: int) -> dict[str, dict]:
    """Return {lowercase_key: {'name': ..., 'url': ..., 'title': ...}} for a guild."""
    saved = _persisted_settings.setdefault(str(guild_id), {})
    favs = saved.setdefault("favorites", {})
    return favs if isinstance(favs, dict) else {}


def _fav_save(guild_id: int, name: str, query: str | None) -> str:
    """Save a track/playlist or the currently playing song as a named favorite."""
    clean_name = name.strip()
    if not clean_name or len(clean_name) > 50:
        return "❌ Favorite name must be between 1 and 50 characters."

    st = _gs(guild_id)
    if query and query.strip():
        url = query.strip()
        title = url
    elif st.now_playing:
        url = st.now_playing["url"]
        title = st.now_playing["title"]
    else:
        return "❌ Nothing is playing — pass a URL or search query: `!fav save <name> <url/search>`."

    favs = _get_favorites(guild_id)
    favs[clean_name.casefold()] = {"name": clean_name, "url": url, "title": title}
    _persisted_settings[str(guild_id)]["favorites"] = favs
    _save_guild_settings()
    return f"⭐ Saved favorite **{clean_name}**: `{title}`"


def _fav_delete(guild_id: int, name: str) -> str:
    """Delete a saved favorite by name."""
    favs = _get_favorites(guild_id)
    key = name.strip().casefold()
    if key not in favs:
        return f"❌ Favorite `{name}` not found."
    removed = favs.pop(key)
    _save_guild_settings()
    return f"🗑 Deleted favorite **{removed['name']}**."


def _fav_list_embed(guild_id: int) -> discord.Embed:
    """Build an Embed showing all saved favorites for a guild."""
    favs = _get_favorites(guild_id)
    embed = discord.Embed(title="⭐ Saved Favorites", colour=discord.Colour.gold())
    if not favs:
        embed.description = "No favorites saved yet.\nUse `/fav save <name>` while playing a song, or pass a URL/playlist."
        return embed
    lines = [
        f"• **{entry['name']}** — {entry['title']}"
        for entry in sorted(favs.values(), key=lambda e: e["name"].casefold())
    ]
    text = "\n".join(lines)
    if len(text) > 3900:
        text = text[:3900] + "\n…"
    embed.description = text
    return embed


def _resolve_game(game: str) -> str | None:
    """Normalize a game key or alias to a SUPPORTED_GAMES key."""
    g = game.strip().casefold()
    aliases = {
        "fn": "fortnite", "fort": "fortnite", "fortnite": "fortnite",
        "st": "steam", "steam": "steam",
    }
    return aliases.get(g)


def _get_user_profiles(user_id: int) -> dict[str, str]:
    """Return {game_key: linked_player} for a Discord user."""
    profiles = _persisted_settings.setdefault("user_profiles", {})
    if not isinstance(profiles, dict):
        profiles = {}
        _persisted_settings["user_profiles"] = profiles
    entry = profiles.setdefault(str(user_id), {})
    return entry if isinstance(entry, dict) else {}


def _set_user_profile(user_id: int, game: str, player: str) -> str:
    """Save a linked game username/ID for a Discord user."""
    game_key = _resolve_game(game)
    if not game_key:
        return f"❌ Unsupported game `{game}`. Supported: {', '.join(SUPPORTED_GAMES.values())}."
    clean = player.strip()
    if not clean or len(clean) > 120:
        return "❌ Player name/ID must be between 1 and 120 characters."
    profiles = _get_user_profiles(user_id)
    profiles[game_key] = clean
    _save_guild_settings()
    return f"🔗 Linked **{SUPPORTED_GAMES[game_key]}** account: `{clean}`"


def _unlink_user_profile(user_id: int, game: str) -> str:
    """Remove a linked game account for a Discord user."""
    game_key = _resolve_game(game)
    if not game_key:
        return f"❌ Unsupported game `{game}`. Supported: {', '.join(SUPPORTED_GAMES.values())}."
    profiles = _get_user_profiles(user_id)
    if game_key not in profiles:
        return f"❌ No **{SUPPORTED_GAMES[game_key]}** account linked."
    profiles.pop(game_key)
    _save_guild_settings()
    return f"🗑 Unlinked your **{SUPPORTED_GAMES[game_key]}** account."


def _profile_embed(member: discord.User | discord.Member) -> discord.Embed:
    """Build an Embed showing a user's linked gaming profiles."""
    profiles = _get_user_profiles(member.id)
    embed = discord.Embed(
        title=f"🎮 {member.display_name}'s Gaming Profiles",
        colour=discord.Colour.blurple(),
    )
    if member.display_avatar:
        embed.set_thumbnail(url=member.display_avatar.url)
    lines = []
    for key, label in SUPPORTED_GAMES.items():
        val = profiles.get(key)
        lines.append(f"• **{label}**: `{val}`" if val else f"• **{label}**: *Not linked*")
    embed.description = "\n".join(lines)
    embed.set_footer(text="Use /link <game> <username> to link an account.")
    return embed


def _fetch_fortnite_stats(username: str) -> tuple[str | None, discord.Embed | None]:
    """Fetch Fortnite Battle Royale stats from fortnite-api.com."""
    api_key = os.getenv("FORTNITE_API_KEY", "").strip()
    if not api_key:
        return "❌ `FORTNITE_API_KEY` is not set. Get a free key at https://dash.fortnite-api.com/", None

    resp = _http.get(
        "https://fortnite-api.com/v2/stats/br/v2",
        headers={"Authorization": api_key},
        params={"name": username},
        timeout=10,
    )
    if resp.status_code == 404:
        return f"❌ Fortnite player `{username}` not found.", None
    if resp.status_code == 403:
        return f"🔒 `{username}`'s Fortnite stats are private.", None
    if resp.status_code != 200:
        return f"❌ Fortnite API returned status {resp.status_code}.", None

    data = resp.json().get("data") or {}
    acct = data.get("account") or {}
    bp   = data.get("battlePass") or {}
    all_stats = (data.get("stats") or {}).get("all") or {}
    overall = all_stats.get("overall") or {}

    if not overall:
        return f"❌ No Battle Royale stats found for `{acct.get('name', username)}`.", None

    hours = overall.get("minutesPlayed", 0) / 60.0
    embed = discord.Embed(
        title=f"🎯 Fortnite Stats — {acct.get('name', username)}",
        colour=discord.Colour.blue(),
    )
    embed.add_field(name="🏆 Wins", value=f"**{overall.get('wins', 0):,}**", inline=True)
    embed.add_field(name="📈 Win Rate", value=f"**{overall.get('winRate', 0):.1f}%**", inline=True)
    embed.add_field(name="⚔️ K/D", value=f"**{overall.get('kd', 0):.2f}**", inline=True)
    embed.add_field(name="💀 Kills", value=f"**{overall.get('kills', 0):,}**", inline=True)
    embed.add_field(name="🎮 Matches", value=f"**{overall.get('matches', 0):,}**", inline=True)
    embed.add_field(name="⏱️ Playtime", value=f"**{hours:,.1f} hrs**", inline=True)

    mode_lines = []
    for mode_key, label in (("solo", "Solo"), ("duo", "Duo"), ("squad", "Squad")):
        m = all_stats.get(mode_key)
        if m:
            mode_lines.append(
                f"**{label}**: {m.get('wins', 0):,} wins · {m.get('kd', 0):.2f} K/D · {m.get('matches', 0):,} matches"
            )
    if mode_lines:
        embed.add_field(name="📊 By Mode", value="\n".join(mode_lines), inline=False)

    bp_level = bp.get("level")
    if bp_level is not None:
        embed.set_footer(text=f"Battle Pass Level {bp_level} · fortnite-api.com")
    return None, embed


def _fetch_fortnite_shop(search: str | None = None) -> tuple[str | None, discord.Embed | None]:
    """Fetch today's Fortnite Item Shop from fortnite-api.com (no API key needed)."""
    resp = _http.get("https://fortnite-api.com/v2/shop", timeout=10)
    if resp.status_code != 200:
        return f"❌ Could not fetch Fortnite Item Shop (status {resp.status_code}).", None

    data = resp.json().get("data") or {}
    entries = data.get("entries") or []
    q = (search or "").strip().casefold()

    items: list[tuple[str, int, str | None]] = []
    seen: set[str] = set()
    for entry in entries:
        bundle = entry.get("bundle") or {}
        br_items = entry.get("brItems") or []
        if not bundle and not br_items:
            continue
        name = bundle.get("name") or (br_items[0].get("name") if br_items else None)
        if not name:
            continue
        if q and q not in name.casefold():
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        price = entry.get("finalPrice", entry.get("regularPrice", 0))
        img = bundle.get("image") or ((br_items[0].get("images") or {}).get("icon") if br_items else None)
        items.append((name, price, img))

    if not items:
        msg = f"❌ No shop items matching `{search}`." if q else "❌ Shop is currently empty."
        return msg, None

    shown = items[:20]
    lines = [f"• **{name}** — `{price:,} V-Bucks`" for name, price, _ in shown]
    title = f"🛒 Fortnite Item Shop — Search: {search}" if q else "🛒 Fortnite Item Shop Today"
    embed = discord.Embed(title=title[:256], description="\n".join(lines), colour=discord.Colour.purple())
    thumb = next((img for _, _, img in shown if img), None)
    if thumb:
        embed.set_thumbnail(url=thumb)
    extra = f"Showing {len(shown)} of {len(items)} items"
    embed.set_footer(text=f"{extra} · fortnite-api.com")
    return None, embed


def _resolve_steam_id(query: str, api_key: str) -> str | None:
    """Resolve a SteamID64, profile URL, or vanity name into a 17-digit SteamID64."""
    q = query.strip().rstrip("/")
    if re.fullmatch(r"7656119\d{10}", q):
        return q

    m_prof = re.search(r"steamcommunity\.com/profiles/(\d{17})", q, re.IGNORECASE)
    if m_prof:
        return m_prof.group(1)

    m_id = re.search(r"steamcommunity\.com/id/([^/?#]+)", q, re.IGNORECASE)
    vanity = m_id.group(1) if m_id else q

    if api_key:
        r = _http.get(
            "https://api.steampowered.com/ISteamUser/ResolveVanityURL/v1/",
            params={"key": api_key, "vanityurl": vanity},
            timeout=10,
        )
        if r.status_code == 200:
            res = r.json().get("response") or {}
            if res.get("success") == 1 and res.get("steamid"):
                return res["steamid"]

    # Fallback via public Steam XML profile
    r_xml = _http.get(f"https://steamcommunity.com/id/{vanity}", params={"xml": "1"}, timeout=10)
    if r_xml.status_code == 200:
        m_xml = re.search(r"<steamID64>(\d{17})</steamID64>", r_xml.text)
        if m_xml:
            return m_xml.group(1)
    return None


def _fetch_steam_stats(query: str) -> tuple[str | None, discord.Embed | None]:
    """Fetch Steam profile summary, owned games, and recent playtime."""
    api_key = os.getenv("STEAM_API_KEY", "").strip()
    if not api_key:
        return "❌ `STEAM_API_KEY` is not set. Get a free key at https://steamcommunity.com/dev/apikey", None

    steam_id = _resolve_steam_id(query, api_key)
    if not steam_id:
        return (
            f"❌ Could not find Steam user `{query}`.\n"
            "Try your custom URL name, full `steamcommunity.com/...` link, or 17-digit SteamID64.",
            None,
        )

    summary_resp = _http.get(
        "https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v2/",
        params={"key": api_key, "steamids": steam_id},
        timeout=10,
    )
    if summary_resp.status_code != 200:
        return f"❌ Steam API returned status {summary_resp.status_code}.", None

    players = (summary_resp.json().get("response") or {}).get("players") or []
    if not players:
        return f"❌ Steam profile `{steam_id}` not found.", None

    p = players[0]
    state_map = {
        0: "⚫ Offline", 1: "🟢 Online", 2: "🔴 Busy",
        3: "🟡 Away", 4: "💤 Snooze", 5: "🔄 Looking to trade", 6: "🎮 Looking to play",
    }
    status_str = state_map.get(p.get("personastate", 0), "⚫ Offline")
    if p.get("gameextrainfo"):
        status_str = f"🎮 Playing **{p['gameextrainfo']}**"

    embed = discord.Embed(
        title=f"🎮 Steam Profile — {p.get('personaname', steam_id)}",
        url=p.get("profileurl"),
        colour=discord.Colour.dark_blue(),
    )
    if p.get("avatarfull"):
        embed.set_thumbnail(url=p["avatarfull"])
    embed.add_field(name="Status", value=status_str, inline=True)

    if p.get("timecreated"):
        embed.add_field(name="Account Created", value=f"<t:{int(p['timecreated'])}:D>", inline=True)

    owned_resp = _http.get(
        "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/",
        params={
            "key": api_key,
            "steamid": steam_id,
            "include_appinfo": 1,
            "include_played_free_games": 1,
        },
        timeout=10,
    )
    owned_data = owned_resp.json().get("response") or {} if owned_resp.status_code == 200 else {}
    games = owned_data.get("games") or []
    if games:
        total_hours = sum(g.get("playtime_forever", 0) for g in games) / 60.0
        embed.add_field(
            name="📚 Library",
            value=f"**{owned_data.get('game_count', len(games)):,}** games · **{total_hours:,.0f} hrs** total",
            inline=True,
        )
        top5 = sorted(games, key=lambda g: g.get("playtime_forever", 0), reverse=True)[:5]
        top_lines = [
            f"`{i}.` **{g.get('name', 'Unknown')}** — {g.get('playtime_forever', 0) / 60:.1f} hrs"
            for i, g in enumerate(top5, 1)
            if g.get("playtime_forever", 0) > 0
        ]
        if top_lines:
            embed.add_field(name="🏆 Most Played", value="\n".join(top_lines), inline=False)
    else:
        embed.add_field(name="📚 Library", value="🔒 Game details are private", inline=True)

    recent_resp = _http.get(
        "https://api.steampowered.com/IPlayerService/GetRecentlyPlayedGames/v1/",
        params={"key": api_key, "steamid": steam_id, "count": 5},
        timeout=10,
    )
    recent_games = (recent_resp.json().get("response") or {}).get("games") or [] if recent_resp.status_code == 200 else []
    if recent_games:
        rec_lines = [
            f"• **{g.get('name', 'Unknown')}** — {g.get('playtime_2weeks', 0) / 60:.1f} hrs (2w)"
            for g in recent_games
        ]
        embed.add_field(name="🕒 Recent Activity", value="\n".join(rec_lines), inline=False)

    embed.set_footer(text=f"SteamID64: {steam_id}")
    return None, embed


async def _stats_response(
    caller: discord.User | discord.Member,
    game:   str,
    player: str | None                    = None,
    user:   discord.User | discord.Member | None = None,
) -> tuple[str | None, discord.Embed | None]:
    """Resolve target player (typed, @mentioned, or caller's linked profile) and fetch stats."""
    game_key = _resolve_game(game)
    if not game_key:
        return f"❌ Unsupported game `{game}`. Supported: {', '.join(SUPPORTED_GAMES.values())}.", None

    target_player = (player or "").strip()
    if not target_player:
        target_member = user or caller
        target_player = _get_user_profiles(target_member.id).get(game_key, "")
        if not target_player:
            who = "You haven't" if target_member.id == caller.id else f"**{target_member.display_name}** hasn't"
            return (
                f"❌ {who} linked a **{SUPPORTED_GAMES[game_key]}** account yet.\n"
                f"Use `/link {game_key} <username>` or pass a player name directly.",
                None,
            )

    loop = asyncio.get_running_loop()
    try:
        if game_key == "fortnite":
            return await loop.run_in_executor(None, _fetch_fortnite_stats, target_player)
        return await loop.run_in_executor(None, _fetch_steam_stats, target_player)
    except Exception as exc:
        return f"❌ Error fetching {SUPPORTED_GAMES[game_key]} stats: {exc}", None


async def _shop_response(search: str | None = None) -> tuple[str | None, discord.Embed | None]:
    """Async wrapper for Fortnite Item Shop lookup."""
    try:
        return await asyncio.get_running_loop().run_in_executor(None, _fetch_fortnite_shop, search)
    except Exception as exc:
        return f"❌ Error fetching Fortnite Item Shop: {exc}", None


def _make_query(text: str) -> str:
    """Return a yt-dlp query: URL unchanged, plain text wrapped as ytsearch1:."""
    t = text.strip()
    return t if _is_url(t) else f"ytsearch1:{t}"


def _get_quote() -> str:
    data = _http.get("https://zenquotes.io/api/random", timeout=10).json()
    return f"\"{data[0]['q']}\" — {data[0]['a']}"


def _resolve_governorate(query: str) -> str | None:
    """Match an English or Arabic governorate name/key case-insensitively."""
    q = query.strip().casefold()
    if not q:
        return None
    for key, (name_en, name_ar, _, _) in EGYPT_GOVERNORATES.items():
        if q in (key.casefold(), name_en.casefold(), name_ar.casefold()):
            return key
    # Fallback substring match if unambiguous or first match
    for key, (name_en, name_ar, _, _) in EGYPT_GOVERNORATES.items():
        if q in name_en.casefold() or q in name_ar.casefold():
            return key
    return None


def _cached_prayer_times(governorate: str = DEFAULT_ADHAN_GOV) -> dict[str, str] | None:
    """Return today's cached prayer times if already in RAM, else None."""
    gov = governorate if governorate in EGYPT_GOVERNORATES else DEFAULT_ADHAN_GOV
    entry = _prayer_cache.get(gov)
    if entry and entry.get("date") == _cairo_today():
        return entry["times"]
    return None


def _prayer_times_today(governorate: str = DEFAULT_ADHAN_GOV) -> dict[str, str]:
    """
    Return {prayer_name: 'HH:MM'} for an Egyptian governorate using the AlAdhan REST API.
    Result is cached per governorate per Cairo calendar day.
    Falls back to the previous cached times on network error.
    """
    gov   = governorate if governorate in EGYPT_GOVERNORATES else DEFAULT_ADHAN_GOV
    today = _cairo_today()
    entry = _prayer_cache.get(gov)
    if entry and entry.get("date") == today:
        return entry["times"]

    _, _, lat, lon = EGYPT_GOVERNORATES[gov]
    try:
        resp = _http.get(
            "https://api.aladhan.com/v1/timings",
            params={
                "latitude":       lat,
                "longitude":      lon,
                "method":         "5",
                "timezonestring": "Africa/Cairo",
            },
            timeout=10,
        )
        resp.raise_for_status()
        raw   = resp.json()["data"]["timings"]
        # Strip optional trailing timezone label e.g. "05:30 (EET)" → "05:30"
        times = {p: raw[p].split()[0] for p in PRAYER_NAMES}
        _prayer_cache[gov] = {"date": today, "times": times}
        print(f"[Adhan] Prayer times for {gov} ({today}): {times}")
        return times
    except Exception as exc:
        print(f"[Adhan] Could not fetch prayer times for {gov}: {exc}")
        return entry.get("times", {}) if entry else {}


def _prayer_mention(guild: discord.Guild) -> str:
    """
    Return a mention string for the Prayer role on this guild.
    Falls back to the plain string '@everyone' if the role does not exist.
    """
    role = discord.utils.get(guild.roles, name=PRAYER_ROLE_NAME)
    return role.mention if role else "@everyone"


# ┌─────────────────────────────────────────────────────────────────────────────┐
# │  yt-dlp / subprocess helpers                                                │
# └─────────────────────────────────────────────────────────────────────────────┘

def _ffmpeg_before_options(
    stream_url:   str,
    http_headers: dict[str, str] | None = None,
) -> str:
    """
    Build FFmpeg before_options:
      - -threads 1 prevents FFmpeg from spawning one thread per host core on shared hosts.
      - Reconnect flags keep direct HTTP(S) audio streams alive across transient drops.
      - Optional -headers forwards yt-dlp's User-Agent / Referer / cookies to CDN URLs.
    """
    parts = ["-threads", "1"]
    if stream_url.startswith(("http://", "https://")):
        parts.extend([
            "-reconnect", "1",
            "-reconnect_streamed", "1",
            "-reconnect_delay_max", "5",
        ])
        if http_headers:
            header_lines = "".join(
                f"{k}: {v}\r\n"
                for k, v in http_headers.items()
                if k.lower() != "accept-encoding"
                and "\r" not in str(v)
                and "\n" not in str(v)
            )
            if header_lines:
                parts.extend(["-headers", shlex.quote(header_lines)])
    return " ".join(parts)


def _ffmpeg_options(volume: float = 1.0, *, codec: str | None = None) -> str:
    """
    Build FFmpeg output options: strip non-audio streams, use fastest Opus
    complexity when encoding with libopus, and apply volume only when != 100%.
    """
    parts = ["-vn", "-sn", "-dn"]
    if codec != "copy":
        parts.extend(["-compression_level", "0"])
    vol = min(max(volume, 0.0), 2.0)
    if abs(vol - 1.0) >= 1e-4:
        parts.extend(["-af", f"volume={vol:.4f}"])
    return " ".join(parts)


def _local_opus_source(path: str, *, pad_seconds: int = 0) -> discord.FFmpegOpusAudio:
    """Build a single-threaded FFmpegOpusAudio source for local clips (skips Python Opus encoding)."""
    opts = _ffmpeg_options()
    if pad_seconds > 0:
        opts = f'{opts} -af "apad=pad_dur={pad_seconds}"'
    # discord.py treats codec="libopus" as streamcopy (-c:a copy); None selects -c:a libopus.
    return discord.FFmpegOpusAudio(
        path,
        codec=None,
        bitrate=96,
        before_options="-threads 1",
        options=opts,
    )


def _yt_update() -> None:
    """
    Update yt-dlp[default] (includes the yt-dlp-ejs JS shim required for
    YouTube since v2025.11.12) inside a fully isolated child process.

    Running pip inside the bot process inflates RSS permanently because
    Python's allocator never returns freed blocks to the OS. Using Popen
    keeps all of pip's memory in the child; the OS reclaims it on exit.
    """
    try:
        import yt_dlp
        print(f"[yt-dlp] {yt_dlp.version.__version__} — checking for updates…")
    except Exception:
        print("[yt-dlp] Not importable — skipping update.")
        return

    try:
        proc = subprocess.Popen(
            [sys.executable, "-m", "pip", "install", "-qU", "yt-dlp[default]"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        _, stderr = proc.communicate(timeout=180)
        if proc.returncode == 0:
            try:
                import importlib
                import yt_dlp.version as _v
                importlib.reload(_v)
                print(f"[yt-dlp] updated → {_v.__version__}")
            except Exception:
                print("[yt-dlp] updated (version reload failed)")
        else:
            print(f"[yt-dlp] update failed: {(stderr or '').strip()}")
    except subprocess.TimeoutExpired:
        proc.kill()
        print("[yt-dlp] update timed out")
    except Exception as exc:
        print(f"[yt-dlp] auto-update skipped: {exc}")


# ┌─────────────────────────────────────────────────────────────────────────────┐
# │  YTDLPSource                                                                │
# │                                                                             │
# │  Architecture:                                                              │
# │    short-lived yt-dlp (-f bestaudio/best --dump-single-json) ──► direct URL │
# │    ──► discord.FFmpegOpusAudio (remuxes Opus directly when possible)        │
# │                                                                             │
# │  yt-dlp exits as soon as it resolves the direct audio stream URL, so only   │
# │  a single-threaded FFmpeg process stays alive during playback.              │
# └─────────────────────────────────────────────────────────────────────────────┘

def _ydl_extract(target: str, **extra_opts) -> dict:
    """Run yt_dlp.YoutubeDL.extract_info in-process without spawning a Python subprocess."""
    import yt_dlp

    opts = {"quiet": True, "no_warnings": True, **extra_opts}
    if _cookies_ok():
        opts["cookiefile"] = COOKIES_FILE
    with yt_dlp.YoutubeDL(opts) as ydl:
        data = ydl.extract_info(target, download=False)
    if not isinstance(data, dict):
        raise RuntimeError("yt-dlp returned no metadata.")
    return data


class YTDLPSource(discord.FFmpegOpusAudio):
    """Direct-stream FFmpeg Opus audio source resolved via in-process yt-dlp."""

    def __init__(
        self,
        stream_url:     str,
        *,
        title:          str,
        url:            str,
        before_options: str,
        options:        str,
        codec:          str | None = None,
        bitrate:        int = 128,
    ) -> None:
        super().__init__(
            stream_url,
            codec=codec,
            bitrate=bitrate,
            before_options=before_options,
            options=options,
        )
        self.title = title
        self.url   = url

    @classmethod
    async def resolve(cls, query: str) -> dict:
        """
        Resolve `query` (URL or search terms) in-process via yt-dlp
        using `bestaudio/best` and return track metadata + direct stream URL.
        """
        loop = asyncio.get_running_loop()

        def _extract() -> dict:
            data = _ydl_extract(
                _make_query(query),
                format="bestaudio[acodec=opus][protocol=https]/bestaudio[acodec=opus]/bestaudio/best",
                noplaylist=True,
            )
            if "entries" in data:
                entries = [e for e in (data.get("entries") or []) if e]
                if not entries:
                    raise RuntimeError("No playable audio found.")
                data = entries[0]

            stream_url = data.get("url")
            if not stream_url:
                req_formats = data.get("requested_formats") or []
                if req_formats:
                    stream_url = req_formats[0].get("url")
            if not stream_url:
                raise RuntimeError("yt-dlp did not return a playable audio stream URL.")

            title = data.get("title") or query
            webpage_url = (
                data.get("webpage_url")
                or (query if _is_url(query) else None)
                or data.get("original_url")
                or stream_url
            )
            return {
                "title":        title,
                "webpage_url":  webpage_url,
                "stream_url":   stream_url,
                "http_headers": data.get("http_headers") or {},
                "acodec":       (data.get("acodec") or "").lower(),
                "ext":          (data.get("ext") or "").lower(),
                "abr":          data.get("abr"),
            }

        return await loop.run_in_executor(None, _extract)

    @classmethod
    def from_info(cls, info: dict, volume: float = 1.0) -> YTDLPSource:
        """Build a streaming FFmpegOpusAudio source (copying Opus directly at 100% volume)."""
        stream_url = info["stream_url"]
        vol        = min(max(volume, 0.0), 2.0)
        is_unity   = abs(vol - 1.0) < 1e-4
        is_opus    = info.get("acodec") == "opus" and info.get("ext") in ("webm", "ogg", "opus")
        # Pass None when transcoding/filtering so discord.py emits -c:a libopus instead of -c:a copy.
        codec      = "copy" if (is_unity and is_opus) else None

        raw_abr = info.get("abr")
        bitrate = int(min(max(raw_abr, 64), 128)) if isinstance(raw_abr, (int, float)) and raw_abr > 0 else 96

        return cls(
            stream_url,
            title=info["title"],
            url=info["webpage_url"],
            before_options=_ffmpeg_before_options(stream_url, info.get("http_headers")),
            options=_ffmpeg_options(volume, codec=codec),
            codec=codec,
            bitrate=bitrate,
        )

    @classmethod
    async def from_url(cls, query: str, volume: float = 1.0) -> YTDLPSource:
        """Resolve `query` and return a ready-to-play direct FFmpeg stream."""
        info = await cls.resolve(query)
        return cls.from_info(info, volume=volume)


async def _extract_playlist(url: str, limit: int = MAX_PLAYLIST_TRACKS) -> tuple[str, list[dict]]:
    """
    Resolve up to `limit` playable entries from a YouTube playlist URL without
    downloading media bytes. Returns (playlist_title, [{"url": ..., "title": ...}]).
    """
    loop = asyncio.get_running_loop()

    def _run() -> tuple[str, list[dict]]:
        data = _ydl_extract(
            url,
            extract_flat="in_playlist",
            playlistend=limit,
        )
        pl_title = data.get("title") or "Playlist"
        items: list[dict] = []
        for entry in data.get("entries") or []:
            if not entry:
                continue
            title = entry.get("title") or "Unknown track"
            if title in ("[Private video]", "[Deleted video]"):
                continue
            vid_url = entry.get("url") or entry.get("webpage_url")
            if not vid_url and entry.get("id"):
                vid_url = f"https://www.youtube.com/watch?v={entry['id']}"
            if vid_url and not vid_url.startswith("http"):
                vid_url = f"https://www.youtube.com/watch?v={vid_url}"
            if vid_url:
                items.append({"url": vid_url, "title": title})
        return pl_title, items

    return await loop.run_in_executor(None, _run)


# ┌─────────────────────────────────────────────────────────────────────────────┐
# │  Voice helpers                                                              │
# └─────────────────────────────────────────────────────────────────────────────┘

async def _ensure_voice(ctx: commands.Context) -> discord.VoiceClient | None:
    """Connect to / move to the invoking user's voice channel."""
    if not ctx.author.voice:
        await ctx.send("You must be in a voice channel first.")
        return None
    vc: discord.VoiceClient | None = ctx.guild.voice_client
    try:
        if vc is None or not vc.is_connected():
            return await ctx.author.voice.channel.connect()
        if vc.channel != ctx.author.voice.channel:
            await vc.move_to(ctx.author.voice.channel)
        return vc
    except Exception as exc:
        await ctx.send(f"Could not join voice channel: {exc}")
        return None


def _stop_vc(vc: discord.VoiceClient) -> None:
    """Stop playback; discord.py calls source.cleanup() automatically."""
    if vc.is_playing() or vc.is_paused():
        vc.stop()


class PlayerControlsView(discord.ui.View):
    """Interactive playback control buttons attached to the Now Playing message."""

    def __init__(self, guild_id: int) -> None:
        super().__init__(timeout=3600)
        self.guild_id = guild_id
        self.sync_buttons()

    def sync_buttons(self, *, disabled: bool = False) -> None:
        st    = _gs(self.guild_id)
        guild = bot.get_guild(self.guild_id)
        vc    = guild.voice_client if guild else None
        paused = bool(vc and vc.is_paused())

        self.pause_resume_btn.label = "▶ Resume" if paused else "⏸ Pause"
        loop_labels = {
            LoopMode.OFF:   "🔁 Loop: Off",
            LoopMode.TRACK: "🔂 Loop: Track",
            LoopMode.QUEUE: "🔁 Loop: Queue",
        }
        self.loop_btn.label = loop_labels[st.loop_mode]
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = disabled

    async def _require_voice(self, interaction: discord.Interaction) -> discord.VoiceClient | None:
        if not interaction.guild:
            return None
        vc = interaction.guild.voice_client
        user_voice = getattr(interaction.user, "voice", None)
        if not vc or not vc.is_connected() or not user_voice or user_voice.channel != vc.channel:
            await interaction.response.send_message(
                "Join my voice channel to use the player controls.", ephemeral=True
            )
            return None
        return vc

    async def on_timeout(self) -> None:
        st = _gs(self.guild_id)
        if st.player_view is self and st.player_message is not None:
            self.sync_buttons(disabled=True)
            try:
                await st.player_message.edit(view=self)
            except Exception:
                pass
            st.player_message = None
            st.player_view = None

    @discord.ui.button(label="⏸ Pause", style=discord.ButtonStyle.secondary, row=0)
    async def pause_resume_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        vc = await self._require_voice(interaction)
        if not vc:
            return
        if vc.is_playing():
            vc.pause()
        elif vc.is_paused():
            vc.resume()
        else:
            await interaction.response.send_message("Nothing is playing right now.", ephemeral=True)
            return
        self.sync_buttons()
        await interaction.response.edit_message(view=self)

    @discord.ui.button(label="⏭ Skip", style=discord.ButtonStyle.primary, row=0)
    async def skip_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        vc = await self._require_voice(interaction)
        if not vc:
            return
        st = _gs(self.guild_id)
        if vc.is_playing() or vc.is_paused():
            title = st.now_playing["title"] if st.now_playing else "current track"
            _stop_vc(vc)
            await interaction.response.send_message(f"⏭ Skipped **{title}**.", ephemeral=True)
        else:
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)

    @discord.ui.button(label="⏹ Stop", style=discord.ButtonStyle.danger, row=0)
    async def stop_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        vc = await self._require_voice(interaction)
        if not vc:
            return
        _stop_vc(vc)
        await vc.disconnect()
        _reset_guild(self.guild_id)
        self.sync_buttons(disabled=True)
        self.stop()
        await interaction.response.edit_message(content="⏹ Stopped and disconnected.", view=self)

    @discord.ui.button(label="🔁 Loop: Off", style=discord.ButtonStyle.secondary, row=0)
    async def loop_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        vc = await self._require_voice(interaction)
        if not vc:
            return
        st = _gs(self.guild_id)
        order = [LoopMode.OFF, LoopMode.TRACK, LoopMode.QUEUE]
        st.loop_mode = order[(order.index(st.loop_mode) + 1) % len(order)]
        self.sync_buttons()
        await interaction.response.edit_message(view=self)

    @discord.ui.button(label="🔀 Shuffle", style=discord.ButtonStyle.secondary, row=0)
    async def shuffle_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        vc = await self._require_voice(interaction)
        if not vc:
            return
        st = _gs(self.guild_id)
        if len(st.queue) < 2:
            await interaction.response.send_message("Need at least 2 tracks in the queue to shuffle.", ephemeral=True)
            return
        lst = list(st.queue)
        random.shuffle(lst)
        st.queue = collections.deque(lst)
        await interaction.response.send_message(f"🔀 Shuffled **{len(st.queue)}** tracks.", ephemeral=True)


async def _disable_player_controls(st: GuildState) -> None:
    """Disable buttons on any existing Now Playing message for this guild."""
    msg, view = st.player_message, st.player_view
    st.player_message = None
    st.player_view    = None
    if isinstance(view, PlayerControlsView):
        view.sync_buttons(disabled=True)
        view.stop()
    if msg is not None:
        try:
            await msg.edit(view=view)
        except Exception:
            pass


def _reset_guild(guild_id: int) -> None:
    """Clear all playback state for a guild (called on disconnect / manual kick)."""
    st = _gs(guild_id)
    st.track_gen  += 1
    st.queue.clear()
    st.now_playing = None
    st.loop_mode   = LoopMode.OFF
    st.idle_since  = None
    if st.player_message is not None or st.player_view is not None:
        try:
            asyncio.get_running_loop().create_task(_disable_player_controls(st))
        except RuntimeError:
            st.player_message = None
            st.player_view    = None


# ┌─────────────────────────────────────────────────────────────────────────────┐
# │  Queue logic                                                                │
# └─────────────────────────────────────────────────────────────────────────────┘

def _begin_playback(
    guild:  discord.Guild,
    vc:     discord.VoiceClient,
    source: YTDLPSource,
) -> None:
    """Start `source` on `vc` and wire `_after` -> `_next_track`. Caller holds st.lock."""
    st = _gs(guild.id)
    st.now_playing = {"url": source.url, "title": source.title}
    st.idle_since  = None
    st.track_gen  += 1
    gen            = st.track_gen

    def _after(err, _guild: discord.Guild = guild, _gen: int = gen) -> None:
        if err:
            print(f"[Player:{_guild.id}] {err}")
        asyncio.run_coroutine_threadsafe(_next_track(_guild, _gen), bot.loop)

    vc.play(source, after=_after)


async def _advance_queue(guild: discord.Guild) -> None:
    """
    Play the next item in the queue according to the current loop mode.
    Must be called while holding st.lock. Uses iteration, not recursion,
    so a run of failed tracks cannot stack-overflow.
    """
    st = _gs(guild.id)
    vc: discord.VoiceClient | None = guild.voice_client

    if vc is None or not vc.is_connected():
        st.now_playing = None
        await _disable_player_controls(st)
        return

    # Apply loop mode before consuming the queue
    if st.loop_mode == LoopMode.TRACK and st.now_playing:
        st.queue.appendleft(dict(st.now_playing))
    elif st.loop_mode == LoopMode.QUEUE and st.now_playing:
        st.queue.append(dict(st.now_playing))

    while st.queue:
        item = st.queue.popleft()
        try:
            source = await YTDLPSource.from_url(item["url"], volume=st.volume)
        except Exception as exc:
            print(f"[Queue:{guild.id}] Skipping '{item.get('title', item['url'])}': {exc}")
            continue

        _begin_playback(guild, vc, source)
        if st.player_message is not None and isinstance(st.player_view, PlayerControlsView):
            st.player_view.sync_buttons()
            try:
                await st.player_message.edit(
                    content=f"▶ Now playing: **{source.title}**",
                    view=st.player_view,
                )
            except Exception:
                pass
        return

    st.now_playing = None
    await _disable_player_controls(st)


async def _next_track(guild: discord.Guild, gen: int) -> None:
    """Acquire the guild lock and advance the queue. Called from the after= thread."""
    st = _gs(guild.id)
    async with st.lock:
        if gen != st.track_gen:
            return
        await _advance_queue(guild)


# ┌─────────────────────────────────────────────────────────────────────────────┐
# │  Bot events                                                                 │
# └─────────────────────────────────────────────────────────────────────────────┘

@bot.event
async def on_ready() -> None:
    global _startup_done
    print(f"Logged in as {bot.user}")

    if not _startup_done:
        _startup_done = True
        try:
            import davey  # type: ignore
            print(f"[Voice] discord.py {discord.__version__} · davey {davey.__version__} (DAVE E2EE ready)")
        except ImportError:
            print(f"[Voice] WARNING: discord.py {discord.__version__} without davey — voice audio may fail!")
        if _cookies_ok():
            print("[yt-dlp] cookies.txt found — authenticated mode active.")
        else:
            print("[yt-dlp] WARNING: no cookies.txt — YouTube may block playback.")
            print("         Place 'cookies.txt' next to main.py and restart.")

        hayat_files = _hayat_sound_files()
        if hayat_files:
            print(f"[Hayat] {len(hayat_files)} sound file(s) found — random drop-ins active.")
        else:
            print("[Hayat] WARNING: no hayat.mp3 or sounds/ files found — drop-ins paused until added.")

        try:
            synced = await bot.tree.sync()
            names = ", ".join(c.name for c in synced)
            print(f"[Slash] Synced {len(synced)} application command(s): {names}")
        except Exception as exc:
            print(f"[Slash] Sync failed: {exc}")

        if os.getenv("AUTO_UPDATE_YTDLP", "").strip() == "1":
            asyncio.get_running_loop().run_in_executor(None, _yt_update)

    if not check_prayer_times.is_running():
        check_prayer_times.start()
    if not check_idle.is_running():
        check_idle.start()
    if not check_hayat.is_running():
        check_hayat.start()


@bot.event
async def on_message(message: discord.Message) -> None:
    if message.author == bot.user:
        return
    await bot.process_commands(message)


@bot.event
async def on_command_error(ctx: commands.Context, error: Exception) -> None:
    if isinstance(error, CommandNotFound):
        return
    raise error


@bot.event
async def on_disconnect() -> None:
    print("[Gateway] Disconnected — will attempt to reconnect…")


@bot.event
async def on_resumed() -> None:
    print("[Gateway] Session resumed.")


@bot.event
async def on_voice_state_update(
    member: discord.Member,
    before: discord.VoiceState,
    after:  discord.VoiceState,
) -> None:
    guild = member.guild

    # ── Bot was disconnected from voice ───────────────────────────────────────
    if member == bot.user and before.channel and not after.channel:
        vc: discord.VoiceClient | None = guild.voice_client
        if vc is not None:
            # VoiceClient still exists → discord.py is mid-reconnect. Leave it.
            print(f"[Voice] Transient disconnect in {guild.name} — reconnecting…")
            return
        # VoiceClient is gone → genuinely disconnected; safe to clear state.
        _reset_guild(guild.id)
        print(f"[Voice] Bot disconnected from {guild.name} — state cleared.")
        return

    # ── Track when bot's channel becomes empty (for auto-disconnect timer) ────
    if before.channel and before.channel != after.channel:
        humans = [m for m in before.channel.members if not m.bot]
        vc     = guild.voice_client
        if vc and vc.channel == before.channel and not humans:
            _gs(guild.id).idle_since = datetime.datetime.utcnow()
        elif humans:
            _gs(guild.id).idle_since = None


# ┌─────────────────────────────────────────────────────────────────────────────┐
# │  Background tasks                                                           │
# └─────────────────────────────────────────────────────────────────────────────┘

@tasks.loop(seconds=60)
async def check_idle() -> None:
    """Auto-disconnect from voice channels that have been empty for IDLE_TIMEOUT."""
    for guild in bot.guilds:
        vc = guild.voice_client
        if not vc or not vc.is_connected():
            continue

        humans = [m for m in vc.channel.members if not m.bot]
        st     = _gs(guild.id)

        if not humans:
            if st.idle_since is None:
                st.idle_since = datetime.datetime.utcnow()
            elapsed = (datetime.datetime.utcnow() - st.idle_since).total_seconds()
            if elapsed >= IDLE_TIMEOUT:
                _stop_vc(vc)
                await vc.disconnect()
                _reset_guild(guild.id)
                print(f"[Idle] Auto-disconnected from {guild.name} ({IDLE_TIMEOUT}s empty).")
        else:
            st.idle_since = None


@check_idle.before_loop
async def _before_idle() -> None:
    await bot.wait_until_ready()


async def _resume_interrupted(
    guild:        discord.Guild,
    interrupted:  dict | None,
    orig_channel: discord.VoiceChannel | None,
    text_ch:      discord.TextChannel | None,
    reason:       str,
) -> None:
    """
    Auto-resume an interrupted track/queue after Adhan or Hayat finishes.
    Falls back to posting a !play hint if voice is empty or resume fails.
    """
    if not interrupted:
        return

    st = _gs(guild.id)
    vc: discord.VoiceClient | None = guild.voice_client

    if vc and vc.is_connected():
        target = orig_channel or vc.channel
        if target and any(not m.bot for m in target.members):
            try:
                if vc.channel.id != target.id:
                    await vc.move_to(target)
                async with st.lock:
                    st.queue.appendleft(interrupted)
                    st.now_playing = None
                    await _advance_queue(guild)
                if st.now_playing:
                    if text_ch:
                        try:
                            await text_ch.send(
                                f"▶ Resumed after {reason}: **{st.now_playing['title']}**"
                            )
                        except Exception:
                            pass
                    return
            except Exception as exc:
                print(f"[Resume:{guild.id}] Auto-resume failed: {exc}")

    await _disable_player_controls(st)
    if text_ch:
        q_hint = f" ({len(st.queue)} more in queue)" if st.queue else ""
        try:
            await text_ch.send(
                f"⏸ Playback stopped for {reason}{q_hint}.\n"
                f"Use `!play {interrupted['url']}` to resume **{interrupted['title']}**."
            )
        except Exception:
            pass


async def _run_guild_adhan(
    guild:        discord.Guild,
    prayer:       str,
    time_now:     str,
    adhan_exists: bool,
) -> None:
    """Announce and play Adhan in all occupied voice channels of one guild."""
    st      = _gs(guild.id)
    arabic  = PRAYER_ARABIC[prayer]
    _, gov_ar, _, _ = EGYPT_GOVERNORATES.get(st.adhan_gov, EGYPT_GOVERNORATES[DEFAULT_ADHAN_GOV])

    text_ch = _guild_text_channel(guild)
    if text_ch:
        mention = _prayer_mention(guild)
        try:
            await text_ch.send(
                f"{mention}\n"
                f"🕌 حان وقت {arabic} ({gov_ar}) — {time_now}\n"
                f"اللهم اجعلنا من المحافظين على الصلاة 🤲"
            )
        except discord.Forbidden:
            print(f"[Adhan] No send permission in #{text_ch.name} ({guild.name})")
        except Exception as exc:
            print(f"[Adhan] Text error in {guild.name}: {exc}")

    if not adhan_exists:
        return

    occupied = _occupied_voice_channels(guild)
    if not occupied:
        return

    existing_vc: discord.VoiceClient | None = guild.voice_client
    interrupted: dict | None = None
    orig_channel: discord.VoiceChannel | None = None
    if existing_vc and existing_vc.is_connected() and existing_vc.is_playing() and st.now_playing:
        interrupted  = dict(st.now_playing)
        orig_channel = existing_vc.channel
        st.track_gen  += 1
        st.now_playing = None

    st.adhan_playing = True
    try:
        coros = []

        for channel in occupied:
            we_connected = False
            vc = None
            try:
                if existing_vc and existing_vc.is_connected():
                    if existing_vc.channel.id != channel.id:
                        await existing_vc.move_to(channel)
                    vc = existing_vc
                else:
                    vc = await channel.connect()
                    we_connected = True
            except Exception as exc:
                print(f"[Adhan] Cannot connect to {guild.name}/{channel.name}: {exc}")
                continue

            coros.append(_adhan_in_channel(vc, guild, channel, we_connected))

        if coros:
            await asyncio.gather(*coros, return_exceptions=True)
    finally:
        st.adhan_playing = False

    await _resume_interrupted(guild, interrupted, orig_channel, text_ch, "Adhan")


@tasks.loop(minutes=1)
async def check_prayer_times() -> None:
    """
    Fire at each of the five daily prayer times for each guild's configured
    Egyptian governorate.
    """
    today        = _cairo_today()
    time_now     = _cairo_hhmm()
    adhan_exists = os.path.exists(ADHAN_FILE)

    loop = asyncio.get_running_loop()
    for guild in bot.guilds:
        st    = _gs(guild.id)
        if not st.adhan_enabled:
            continue
        times = _cached_prayer_times(st.adhan_gov)
        if times is None:
            times = await loop.run_in_executor(None, _prayer_times_today, st.adhan_gov)

        prayer = next((n for n, t in times.items() if t == time_now), None)
        if prayer is None:
            continue

        key = f"{today}:{prayer}"
        if st.last_adhan_key == key:
            continue
        st.last_adhan_key = key

        print(f"[Adhan] {PRAYER_ARABIC[prayer]} ({st.adhan_gov} @ {time_now}) in {guild.name}")
        if not adhan_exists:
            print(f"[Adhan] Sound file missing: '{ADHAN_FILE}'")

        asyncio.create_task(_run_guild_adhan(guild, prayer, time_now, adhan_exists))


@check_prayer_times.before_loop
async def _before_prayer() -> None:
    await bot.wait_until_ready()


async def _adhan_in_channel(
    vc:           discord.VoiceClient,
    guild:        discord.Guild,
    channel:      discord.VoiceChannel,
    we_connected: bool,
) -> None:
    """Play ADHAN_FILE in one voice channel, holding the guild lock throughout."""
    st = _gs(guild.id)
    async with st.lock:
        try:
            st.track_gen += 1
            _stop_vc(vc)
            done = asyncio.Event()

            def _after(err) -> None:
                if err:
                    print(f"[Adhan] Playback error {guild.name}/{channel.name}: {err}")
                bot.loop.call_soon_threadsafe(done.set)

            vc.play(_local_opus_source(ADHAN_FILE), after=_after)
            # Timeout prevents a silent ffmpeg crash from hanging the task forever
            await asyncio.wait_for(done.wait(), timeout=ADHAN_TIMEOUT)

        except asyncio.TimeoutError:
            print(f"[Adhan] Timed out in {guild.name}/{channel.name}")
        except Exception as exc:
            print(f"[Adhan] {guild.name}/{channel.name}: {exc}")
        finally:
            if we_connected and vc.is_connected():
                await vc.disconnect()


def _pick_busiest_voice_channel(guild: discord.Guild) -> discord.VoiceChannel | None:
    """Return the occupied voice channel with the most human users (ties broken randomly)."""
    occupied = _occupied_voice_channels(guild)
    if not occupied:
        return None
    counts = {ch: sum(1 for m in ch.members if not m.bot) for ch in occupied}
    max_humans = max(counts.values())
    top = [ch for ch, count in counts.items() if count == max_humans]
    return random.choice(top)


async def _play_hayat_in_guild(guild: discord.Guild, *, test_mode: bool = False) -> str:
    """
    Join the busiest occupied voice channel in `guild`, wait 2-4 seconds,
    play a random Hayat sound file, and disconnect if we connected for it.
    Returns a short status message (used by admin test command).
    """
    sound_files = _hayat_sound_files()
    if not sound_files:
        print(f"[Hayat] No sound files found ('{HAYAT_FILE}' or '{SOUNDS_DIR}')")
        return "❌ No sound files found (`hayat.mp3` or `sounds/`)."
    sound_file = random.choice(sound_files)
    sound_name = os.path.basename(sound_file)

    st = _gs(guild.id)
    if st.adhan_playing:
        return "⏭ Skipped — Adhan is currently playing."
    if st.hayat_playing:
        return "⏭ Skipped — Hayat playback is already in progress."

    target_channel = _pick_busiest_voice_channel(guild)
    if target_channel is None:
        return "❌ No occupied voice channels found."

    perms = target_channel.permissions_for(guild.me)
    if not perms.connect or not perms.speak:
        return f"❌ Missing Connect/Speak permission in **{target_channel.name}**."

    st.hayat_playing = True
    we_connected = False
    vc: discord.VoiceClient | None = None
    interrupted: dict | None = None
    orig_channel: discord.VoiceChannel | None = None

    try:
        existing_vc: discord.VoiceClient | None = guild.voice_client
        if existing_vc and existing_vc.is_connected():
            orig_channel = existing_vc.channel
            if existing_vc.channel.id != target_channel.id:
                await existing_vc.move_to(target_channel)
            vc = existing_vc
        else:
            vc = await target_channel.connect()
            we_connected = True

        await asyncio.sleep(random.uniform(HAYAT_MIN_DELAY, HAYAT_MAX_DELAY))

        if st.adhan_playing:
            return "⏭ Aborted — Adhan started during the delay."
        if not vc.is_connected() or not any(not m.bot for m in vc.channel.members):
            return "⏭ Aborted — everyone left the voice channel."

        async with st.lock:
            if st.adhan_playing or not vc.is_connected():
                return "⏭ Aborted — voice state changed before playback."

            if vc.is_playing() or vc.is_paused():
                if vc.is_playing() and st.now_playing:
                    interrupted = dict(st.now_playing)
                else:
                    await _disable_player_controls(st)
                st.track_gen  += 1
                _stop_vc(vc)
                st.now_playing = None

            done = asyncio.Event()
            play_error: Exception | None = None

            def _after(err) -> None:
                nonlocal play_error
                if err:
                    play_error = err
                    print(f"[Hayat] Playback error {guild.name}/{vc.channel.name}: {err}")
                bot.loop.call_soon_threadsafe(done.set)

            started = asyncio.get_running_loop().time()
            # Pad short clips with 2s of trailing silence so Discord's voice
            # client actually delivers the audio before the stream ends.
            vc.play(_local_opus_source(sound_file, pad_seconds=2), after=_after)
            if not test_mode:
                st.hayat_count += 1
            await asyncio.wait_for(done.wait(), timeout=HAYAT_TIMEOUT)
            elapsed = asyncio.get_running_loop().time() - started

            if play_error:
                return f"❌ Hayat playback error: {play_error}"

            # Extra grace period to let the voice gateway flush buffered packets.
            await asyncio.sleep(1.5)

        print(
            f"[Hayat] Played '{sound_name}' in {guild.name}/{target_channel.name} "
            f"({elapsed:.2f}s, {st.hayat_count}/{HAYAT_MAX_PER_DAY} today)."
        )
        return f"✅ Played `{sound_name}` in **{target_channel.name}** ({elapsed:.2f}s)."

    except asyncio.TimeoutError:
        print(f"[Hayat] Timed out in {guild.name}/{target_channel.name}")
        return "⚠️ Hayat playback timed out."
    except Exception as exc:
        print(f"[Hayat] {guild.name}/{target_channel.name}: {exc}")
        return f"❌ Hayat playback failed: {exc}"
    finally:
        if we_connected and not st.adhan_playing and vc and vc.is_connected():
            try:
                await vc.disconnect()
            except Exception:
                pass
            st.idle_since = None
        st.hayat_playing = False

        if interrupted:
            await _resume_interrupted(
                guild, interrupted, orig_channel, _guild_text_channel(guild), "Hayat"
            )


@tasks.loop(seconds=60)
async def check_hayat() -> None:
    """
    Schedule and trigger random hayat.mp3 voice drop-ins per guild:
      - Only runs when at least one human is in voice.
      - Fires at random intervals between 20 minutes and 2 hours while occupied.
      - Capped at HAYAT_MAX_PER_DAY (16) per Cairo calendar day.
    """
    if not _hayat_sound_files():
        return

    today = _cairo_today()
    now   = datetime.datetime.now(tz=CAIRO_TZ)

    for guild in bot.guilds:
        st = _gs(guild.id)

        if st.hayat_date != today:
            st.hayat_date  = today
            st.hayat_count = 0

        if not st.hayat_enabled or st.hayat_count >= HAYAT_MAX_PER_DAY:
            continue
        if st.adhan_playing or st.hayat_playing:
            continue

        if not _occupied_voice_channels(guild):
            # If a scheduled drop-in passed while nobody was in voice, clear it
            # so a fresh window begins when users next join.
            if st.next_hayat_at is not None and now >= st.next_hayat_at:
                st.next_hayat_at = None
            continue

        if st.next_hayat_at is None:
            delay = random.uniform(HAYAT_MIN_INTERVAL, HAYAT_MAX_INTERVAL)
            st.next_hayat_at = now + datetime.timedelta(seconds=delay)
            print(f"[Hayat] Next drop-in for {guild.name} in {delay / 60:.1f} min.")
            continue

        if now >= st.next_hayat_at:
            st.next_hayat_at = None
            asyncio.create_task(_play_hayat_in_guild(guild, test_mode=False))


@check_hayat.before_loop
async def _before_hayat() -> None:
    await bot.wait_until_ready()


# ┌─────────────────────────────────────────────────────────────────────────────┐
# │  Shared play logic                                                          │
# └─────────────────────────────────────────────────────────────────────────────┘

def _format_ytdlp_error(exc: Exception) -> str:
    err = str(exc)
    if any(k in err.lower() for k in ("sign in", "bot", "login", "confirm")):
        return (
            "❌ YouTube blocked the request (bot detection).\n\n"
            "**Fix:** place `cookies.txt` next to `main.py` and restart.\n"
            "Export it with the **Get cookies.txt LOCALLY** extension while\n"
            "logged into YouTube, then run `!cookies` to confirm."
        )
    return f"❌ Could not start playback: {err}"


async def _do_play(
    guild:       discord.Guild,
    channel:     discord.abc.Messageable,
    vc:          discord.VoiceClient,
    query:       str,
    interaction: discord.Interaction | None = None,
) -> None:
    """
    Core play/queue logic shared by the prefix !play and slash /play commands.
    Supports single tracks, search queries, and YouTube playlists (up to MAX_PLAYLIST_TRACKS).
    """
    st = _gs(guild.id)

    async with st.lock:
        if interaction is not None:
            msg = await interaction.followup.send("🔍 Fetching audio…", wait=True)
        else:
            msg = await channel.send("🔍 Fetching audio…")

        # ── Playlist branch ───────────────────────────────────────────────────
        if _is_playlist_url(query):
            try:
                pl_title, entries = await _extract_playlist(query)
            except Exception as exc:
                await msg.edit(content=_format_ytdlp_error(exc))
                return

            if not entries:
                await msg.edit(content="❌ No playable tracks found in that playlist.")
                return

            if vc.is_playing() or vc.is_paused():
                st.queue.extend(entries)
                await msg.edit(
                    content=f"📋 Queued **{len(entries)}** track(s) from **{pl_title}**."
                )
                return

            source = None
            idx = 0
            while idx < len(entries):
                try:
                    source = await YTDLPSource.from_url(entries[idx]["url"], volume=st.volume)
                    idx += 1
                    break
                except Exception as exc:
                    print(f"[Playlist:{guild.id}] Skipping '{entries[idx]['title']}': {exc}")
                    idx += 1

            if source is None:
                await msg.edit(content="❌ Could not play any tracks from that playlist.")
                return

            remaining = entries[idx:]
            if remaining:
                st.queue.extend(remaining)

            await _disable_player_controls(st)
            _begin_playback(guild, vc, source)
            view = PlayerControlsView(guild.id)
            st.player_message = msg
            st.player_view    = view
            extra = f"\n📋 Queued **{len(remaining)}** more track(s) from **{pl_title}**." if remaining else ""
            await msg.edit(content=f"▶ Now playing: **{source.title}**{extra}", view=view)
            return

        # ── Single track / search branch ──────────────────────────────────────
        try:
            info = await YTDLPSource.resolve(query)
        except Exception as exc:
            await msg.edit(content=_format_ytdlp_error(exc))
            return

        if vc.is_playing() or vc.is_paused():
            st.queue.append({"url": info["webpage_url"], "title": info["title"]})
            await msg.edit(content=f"📋 Queued at position **{len(st.queue)}**: {info['title']}")
            return

        try:
            source = YTDLPSource.from_info(info, volume=st.volume)
        except Exception as exc:
            await msg.edit(content=_format_ytdlp_error(exc))
            return

        await _disable_player_controls(st)
        _begin_playback(guild, vc, source)
        view = PlayerControlsView(guild.id)
        st.player_message = msg
        st.player_view    = view
        await msg.edit(content=f"▶ Now playing: **{source.title}**", view=view)


# ┌─────────────────────────────────────────────────────────────────────────────┐
# │  Prefix commands                                                            │
# └─────────────────────────────────────────────────────────────────────────────┘

@bot.command(name="play", aliases=["p"])
async def cmd_play(ctx: commands.Context, *, query: str = "") -> None:
    """!play <URL or search terms> — play or queue a track."""
    if not query:
        await ctx.send("Usage: `!play <YouTube URL or search terms>`")
        return
    vc = await _ensure_voice(ctx)
    if vc:
        await _do_play(ctx.guild, ctx.channel, vc, query)


@bot.command(name="skip", aliases=["s"])
async def cmd_skip(ctx: commands.Context) -> None:
    """!skip — skip the current track."""
    vc = ctx.guild.voice_client
    st = _gs(ctx.guild.id)
    if vc and (vc.is_playing() or vc.is_paused()):
        title = st.now_playing["title"] if st.now_playing else "current track"
        _stop_vc(vc)
        await ctx.send(f"⏭ Skipped **{title}**.")
    else:
        await ctx.send("Nothing is playing.")


@bot.command(name="pause")
async def cmd_pause(ctx: commands.Context) -> None:
    """!pause — pause playback."""
    vc = ctx.guild.voice_client
    st = _gs(ctx.guild.id)
    if vc and vc.is_playing():
        vc.pause()
        await ctx.send("⏸ Paused.")
    elif vc and vc.is_paused():
        await ctx.send("Already paused — use `!resume` to continue.")
    elif not vc or not vc.is_connected():
        await ctx.send("I'm not in a voice channel.")
    else:
        tip = f"\nUse `!play {st.now_playing['url']}` to restart." if st.now_playing else ""
        await ctx.send(f"Nothing is playing right now.{tip}")


@bot.command(name="resume", aliases=["r"])
async def cmd_resume(ctx: commands.Context) -> None:
    """!resume — resume paused playback."""
    vc = ctx.guild.voice_client
    if vc and vc.is_paused():
        vc.resume()
        await ctx.send("▶ Resumed.")
    elif vc and vc.is_playing():
        await ctx.send("Already playing.")
    else:
        await ctx.send("Nothing to resume.")


@bot.command(name="stop")
async def cmd_stop(ctx: commands.Context) -> None:
    """!stop — stop, clear the queue, and disconnect."""
    vc = ctx.guild.voice_client
    if vc:
        _stop_vc(vc)
        await vc.disconnect()
        _reset_guild(ctx.guild.id)
        await ctx.send("⏹ Stopped and disconnected.")
    else:
        await ctx.send("I'm not in a voice channel.")


@bot.command(name="queue", aliases=["q"])
async def cmd_queue(ctx: commands.Context) -> None:
    """!queue — show the current queue."""
    st = _gs(ctx.guild.id)
    if not st.now_playing and not st.queue:
        await ctx.send("The queue is empty.")
        return
    lines: list[str] = []
    if st.now_playing:
        tag = f" [{st.loop_mode.value}]" if st.loop_mode != LoopMode.OFF else ""
        lines.append(f"▶ **Now playing{tag}:** {st.now_playing['title']}")
    for i, item in enumerate(st.queue, 1):
        lines.append(f"`{i}.` {item['title']}")
    text = "\n".join(lines)
    if len(text) > 1900:
        text = text[:1900] + f"\n… and {len(st.queue)} more."
    await ctx.send(text)


@bot.command(name="nowplaying", aliases=["np"])
async def cmd_nowplaying(ctx: commands.Context) -> None:
    """!nowplaying — show what's currently playing."""
    st = _gs(ctx.guild.id)
    vc = ctx.guild.voice_client
    if st.now_playing and vc and (vc.is_playing() or vc.is_paused()):
        state = "⏸ Paused" if vc.is_paused() else "▶ Playing"
        loop  = f" · loop: `{st.loop_mode.value}`" if st.loop_mode != LoopMode.OFF else ""
        await ctx.send(
            f"{state}{loop}: **{st.now_playing['title']}**\n"
            f"<{st.now_playing['url']}>"
        )
    else:
        await ctx.send("Nothing is playing right now.")


@bot.command(name="volume", aliases=["vol", "v"])
async def cmd_volume(ctx: commands.Context, level: str = "") -> None:
    """!volume [0-200] — get or set playback volume."""
    st = _gs(ctx.guild.id)
    if not level:
        await ctx.send(f"🔊 Current volume: **{int(st.volume * 100)}%**")
        return
    try:
        val = int(level)
        if not 0 <= val <= 200:
            raise ValueError
    except ValueError:
        await ctx.send("Usage: `!volume <0–200>` (100 = default)")
        return
    st.volume = val / 100.0
    await ctx.send(
        f"🔊 Volume set to **{val}%**.\n"
        f"-# Takes effect on the next track (volume is baked into ffmpeg at stream start)."
    )


@bot.command(name="shuffle")
async def cmd_shuffle(ctx: commands.Context) -> None:
    """!shuffle — randomise the queue."""
    st = _gs(ctx.guild.id)
    if len(st.queue) < 2:
        await ctx.send("Need at least 2 tracks in the queue to shuffle.")
        return
    lst = list(st.queue)
    random.shuffle(lst)
    st.queue = collections.deque(lst)
    await ctx.send(f"🔀 Shuffled {len(st.queue)} tracks.")


@bot.command(name="loop", aliases=["l"])
async def cmd_loop(ctx: commands.Context, mode: str = "") -> None:
    """!loop [off|track|queue] — set the loop mode."""
    st      = _gs(ctx.guild.id)
    mapping = {m.value: m for m in LoopMode}
    if not mode:
        await ctx.send(
            f"Current loop mode: `{st.loop_mode.value}`\n"
            "Use `!loop off`, `!loop track`, or `!loop queue`."
        )
        return
    if mode.lower() not in mapping:
        await ctx.send("Valid modes: `off`, `track`, `queue`.")
        return
    st.loop_mode = mapping[mode.lower()]
    labels = {
        LoopMode.OFF:   "🔁 Loop **off**.",
        LoopMode.TRACK: "🔂 Looping **current track**.",
        LoopMode.QUEUE: "🔁 Looping **entire queue**.",
    }
    await ctx.send(labels[st.loop_mode])


def _remove_from_queue(guild_id: int, pos: int) -> str:
    """Remove a 1-indexed item from the guild's queue and return a status message."""
    st = _gs(guild_id)
    if not st.queue:
        return "The queue is empty."
    if not 1 <= pos <= len(st.queue):
        return f"Invalid position. Pick a number between `1` and `{len(st.queue)}`."
    lst = list(st.queue)
    removed = lst.pop(pos - 1)
    st.queue = collections.deque(lst)
    return f"🗑 Removed **#{pos}**: {removed['title']}"


def _skipto_in_queue(guild: discord.Guild, pos: int) -> str:
    """Jump to 1-indexed track `pos` in the queue, dropping earlier queued items."""
    st = _gs(guild.id)
    vc = guild.voice_client
    if not st.queue:
        return "The queue is empty."
    if not 1 <= pos <= len(st.queue):
        return f"Invalid position. Pick a number between `1` and `{len(st.queue)}`."
    lst = list(st.queue)
    target = lst[pos - 1]
    st.queue = collections.deque(lst[pos - 1:])
    if vc and (vc.is_playing() or vc.is_paused()):
        # Clear now_playing so LoopMode.TRACK/QUEUE doesn't re-insert ahead of target.
        st.now_playing = None
        _stop_vc(vc)
    return f"⏭ Skipping to **#{pos}**: {target['title']}"


@bot.command(name="remove", aliases=["rm"])
@commands.guild_only()
async def cmd_remove(ctx: commands.Context, position: str = "") -> None:
    """!remove <number> — remove a track from the queue."""
    try:
        pos = int(position)
    except ValueError:
        await ctx.send("Usage: `!remove <queue number>`")
        return
    await ctx.send(_remove_from_queue(ctx.guild.id, pos))


@bot.command(name="skipto", aliases=["jump"])
@commands.guild_only()
async def cmd_skipto(ctx: commands.Context, position: str = "") -> None:
    """!skipto <number> — skip directly to a track in the queue."""
    try:
        pos = int(position)
    except ValueError:
        await ctx.send("Usage: `!skipto <queue number>`")
        return
    await ctx.send(_skipto_in_queue(ctx.guild, pos))


@bot.command(name="clearqueue", aliases=["cq"])
async def cmd_clearqueue(ctx: commands.Context) -> None:
    """!clearqueue — clear the queue without stopping the current track."""
    st    = _gs(ctx.guild.id)
    count = len(st.queue)
    st.queue.clear()
    await ctx.send(f"🗑 Cleared **{count}** track(s) from the queue.")


@bot.command(name="inspire")
async def cmd_inspire(ctx: commands.Context) -> None:
    """!inspire — get a random inspirational quote."""
    await ctx.send(_get_quote())


@bot.command(name="cookies")
async def cmd_cookies(ctx: commands.Context) -> None:
    """!cookies — check whether cookies.txt is loaded."""
    if _cookies_ok():
        await ctx.send("✅ `cookies.txt` loaded — authenticated YouTube extraction active.")
    else:
        await ctx.send(
            "⚠️ No `cookies.txt` found.\n\n"
            "1. Install **Get cookies.txt LOCALLY** in Chrome/Firefox.\n"
            "2. Log into YouTube in that browser.\n"
            "3. Export → `cookies.txt` → place it next to `main.py`.\n"
            "4. Restart the bot."
        )


def _hayat_status_text(guild_id: int) -> str:
    """Return a short status summary for the guild's Hayat auto drop-in."""
    st     = _gs(guild_id)
    today  = _cairo_today()
    count  = st.hayat_count if st.hayat_date == today else 0
    state  = "enabled" if st.hayat_enabled else "disabled"
    sounds = len(_hayat_sound_files())
    return f"Status: **{state}** · Today: **{count}/{HAYAT_MAX_PER_DAY}** · Sounds: **{sounds}**"


def _toggle_hayat(guild_id: int) -> str:
    """Toggle random voice events for the guild, persist it, and return status."""
    st = _gs(guild_id)
    st.hayat_enabled = not st.hayat_enabled
    if not st.hayat_enabled:
        st.next_hayat_at = None
    _persisted_settings.setdefault(str(guild_id), {})["hayat_enabled"] = st.hayat_enabled
    _save_guild_settings()
    emoji = "✅" if st.hayat_enabled else "⏸"
    label = "enabled" if st.hayat_enabled else "disabled"
    return f"{emoji} Random events **{label}**.\n{_hayat_status_text(guild_id)}"


def _next_prayer_info(times: dict[str, str]) -> tuple[str, str, int] | None:
    """Return (prayer_name, 'HH:MM', unix_ts) for the next upcoming prayer in Cairo time."""
    if not times:
        return None
    now = datetime.datetime.now(tz=CAIRO_TZ)
    for p in PRAYER_NAMES:
        hhmm = times.get(p)
        if not hhmm:
            continue
        try:
            h, m = map(int, hhmm.split(":"))
            dt = now.replace(hour=h, minute=m, second=0, microsecond=0)
            if dt > now:
                return p, hhmm, int(dt.timestamp())
        except Exception:
            continue

    if "Fajr" in times:
        try:
            h, m = map(int, times["Fajr"].split(":"))
            dt = now.replace(hour=h, minute=m, second=0, microsecond=0) + datetime.timedelta(days=1)
            return "Fajr", times["Fajr"], int(dt.timestamp())
        except Exception:
            pass
    return None


async def _adhan_time_response(
    guild:         discord.Guild,
    governorate:   str | None                 = None,
    channel:       discord.TextChannel | None = None,
    reset_channel: bool                       = False,
    enabled:       bool | None                = None,
    toggle:        bool                       = False,
) -> tuple[str | None, discord.Embed | None]:
    """
    Shared handler for !adhan-time and /adhan-time.
    Returns (error_text, embed). Exactly one is non-None.
    """
    st = _gs(guild.id)
    updated_parts: list[str] = []

    if toggle:
        enabled = not st.adhan_enabled
    if enabled is not None:
        st.adhan_enabled = enabled
        _persisted_settings.setdefault(str(guild.id), {})["adhan_enabled"] = enabled
        _save_guild_settings()
        updated_parts.append("Enabled" if enabled else "Disabled")

    if governorate is not None and governorate.strip():
        resolved = _resolve_governorate(governorate)
        if resolved is None:
            return (
                "❌ Unknown Egyptian governorate. Examples: `Cairo`, `Alexandria`, `Giza`, `Aswan`, `Suez`.",
                None,
            )
        st.adhan_gov = resolved
        _persisted_settings.setdefault(str(guild.id), {})["adhan_gov"] = resolved
        _save_guild_settings()
        updated_parts.append("Governorate")

    if reset_channel:
        st.adhan_channel_id = None
        if str(guild.id) in _persisted_settings:
            _persisted_settings[str(guild.id)].pop("adhan_channel_id", None)
            _save_guild_settings()
        updated_parts.append("Channel (Auto)")
    elif channel is not None:
        if not channel.permissions_for(guild.me).send_messages:
            return f"❌ I don't have permission to send messages in {channel.mention}.", None
        st.adhan_channel_id = channel.id
        _persisted_settings.setdefault(str(guild.id), {})["adhan_channel_id"] = channel.id
        _save_guild_settings()
        updated_parts.append("Channel")

    gov_key = st.adhan_gov
    name_en, name_ar, _, _ = EGYPT_GOVERNORATES[gov_key]
    times = await asyncio.get_running_loop().run_in_executor(None, _prayer_times_today, gov_key)

    if updated_parts:
        title = f"🕌 Adhan Updated ({', '.join(updated_parts)}) — {name_en} ({name_ar})"
    else:
        title = f"🕌 Adhan Times — {name_en} ({name_ar})"

    embed = discord.Embed(title=title, colour=discord.Colour.gold())
    if times:
        nxt = _next_prayer_info(times)
        next_name = nxt[0] if nxt else None
        lines = []
        for p in PRAYER_NAMES:
            if p not in times:
                continue
            marker = " ⬅️" if p == next_name else ""
            lines.append(f"{PRAYER_ARABIC[p]}: **{times[p]}**{marker}")
        embed.description = "\n".join(lines)
        if nxt:
            np_name, np_time, np_ts = nxt
            embed.add_field(
                name="⏳ Next Prayer",
                value=f"{PRAYER_ARABIC[np_name]} at **{np_time}** (<t:{np_ts}:R>)",
                inline=False,
            )
    else:
        embed.description = "⚠️ Could not fetch prayer times right now. Will retry automatically."

    resolved_ch = _guild_text_channel(guild)
    if st.adhan_channel_id and resolved_ch and resolved_ch.id == st.adhan_channel_id:
        ch_text = f"{resolved_ch.mention} (custom)"
    elif resolved_ch:
        ch_text = f"{resolved_ch.mention} (auto)"
    else:
        ch_text = "None writable"
    status_text = "✅ Enabled" if st.adhan_enabled else "⏸ Disabled"
    embed.add_field(name="🔔 Adhan Status", value=status_text, inline=True)
    embed.add_field(name="📢 Channel", value=ch_text, inline=True)
    embed.set_footer(text=f"Date: {_cairo_today()} · Africa/Cairo")
    return None, embed


@bot.command(name="adhan-time", aliases=["adhantime", "adhan"])
@commands.guild_only()
async def cmd_adhan_time(ctx: commands.Context, *, arg: str = "") -> None:
    """!adhan-time [governorate | #channel | reset | on | off | toggle] — view or configure Adhan."""
    raw = arg.strip()
    low = raw.lower()
    channel: discord.TextChannel | None = None
    governorate: str | None = None
    reset_channel = False
    enabled: bool | None = None
    toggle = False

    if low in ("on", "enable", "enabled"):
        enabled = True
    elif low in ("off", "disable", "disabled"):
        enabled = False
    elif low == "toggle":
        toggle = True
    elif low in ("reset", "auto"):
        reset_channel = True
    elif raw.startswith("<#") and raw.endswith(">") and raw[2:-1].isdigit():
        ch = ctx.guild.get_channel(int(raw[2:-1]))
        if isinstance(ch, discord.TextChannel):
            channel = ch
        else:
            await ctx.send("❌ Please mention a valid text channel (e.g. `!adhan-time #general`).")
            return
    elif raw:
        governorate = raw

    err, embed = await _adhan_time_response(
        ctx.guild,
        governorate=governorate,
        channel=channel,
        reset_channel=reset_channel,
        enabled=enabled,
        toggle=toggle,
    )
    if err:
        await ctx.send(err)
    else:
        await ctx.send(embed=embed)


@bot.command(name="random-events", aliases=["randomevents", "randomevent"])
@commands.guild_only()
@commands.has_permissions(administrator=True)
async def cmd_random_events(ctx: commands.Context, action: str = "") -> None:
    """!random-events [test|toggle] — admin command to test or toggle random voice events."""
    act = action.strip().lower()
    if act == "test":
        result = await _play_hayat_in_guild(ctx.guild, test_mode=True)
        await ctx.send(result)
    elif act == "toggle":
        await ctx.send(_toggle_hayat(ctx.guild.id))
    else:
        await ctx.send(f"Usage: `!random-events <test|toggle>`\n{_hayat_status_text(ctx.guild.id)}")


@cmd_random_events.error
async def _cmd_random_events_error(ctx: commands.Context, error: Exception) -> None:
    if isinstance(error, commands.MissingPermissions):
        await ctx.send("❌ Administrator permission required.")
    elif isinstance(error, commands.NoPrivateMessage):
        await ctx.send("❌ This command can only be used inside a server.")
    else:
        raise error


async def _lyrics_response(guild_id: int, song: str | None = None) -> tuple[str | None, discord.Embed | None]:
    """Fetch lyrics for `song` or the currently playing track."""
    st = _gs(guild_id)
    query = (song or "").strip()
    if not query:
        if st.now_playing:
            query = st.now_playing["title"]
        else:
            return "❌ Nothing is playing — pass a song name, e.g. `/lyrics <song>`.", None

    try:
        track, artist, lyrics = await asyncio.get_running_loop().run_in_executor(
            None, _fetch_lyrics, query
        )
    except Exception as exc:
        return f"❌ Could not look up lyrics: {exc}", None

    if not lyrics:
        return f"❌ No lyrics found for `{_clean_song_title(query)}`.", None

    title = f"📜 {track}" + (f" — {artist}" if artist else "")
    if len(lyrics) > 3900:
        lyrics = lyrics[:3900] + "\n… (truncated)"
    embed = discord.Embed(title=title[:256], description=lyrics, colour=discord.Colour.blurple())
    embed.set_footer(text="Source: lrclib.net")
    return None, embed


async def _play_sfx_in_channel(
    guild:      discord.Guild,
    channel:    discord.VoiceChannel,
    sound_path: str,
) -> str:
    """Play a clip from the soundboard in `channel` without interrupting active music/Adhan."""
    st = _gs(guild.id)
    if st.adhan_playing or st.hayat_playing:
        return "⏭ Skipped — Adhan or Hayat is currently playing."

    perms = channel.permissions_for(guild.me)
    if not perms.connect or not perms.speak:
        return f"❌ Missing Connect/Speak permission in **{channel.name}**."

    sound_name = os.path.basename(sound_path)
    we_connected = False
    vc: discord.VoiceClient | None = None

    try:
        existing_vc = guild.voice_client
        if existing_vc and existing_vc.is_connected():
            if existing_vc.is_playing() or existing_vc.is_paused():
                return "⏸ Music is currently playing — pause or stop first to play a soundboard clip."
            if existing_vc.channel.id != channel.id:
                await existing_vc.move_to(channel)
            vc = existing_vc
        else:
            vc = await channel.connect()
            we_connected = True

        async with st.lock:
            if vc.is_playing() or vc.is_paused():
                return "⏸ Music is currently playing — pause or stop first to play a soundboard clip."

            done = asyncio.Event()
            play_err: Exception | None = None

            def _after(err) -> None:
                nonlocal play_err
                if err:
                    play_err = err
                bot.loop.call_soon_threadsafe(done.set)

            vc.play(_local_opus_source(sound_path, pad_seconds=2), after=_after)
            await asyncio.wait_for(done.wait(), timeout=HAYAT_TIMEOUT)
            if play_err:
                return f"❌ Soundboard playback error: {play_err}"
            await asyncio.sleep(1.0)

        return f"🔊 Played `{sound_name}` in **{channel.name}**."
    except asyncio.TimeoutError:
        return "⚠️ Soundboard playback timed out."
    except Exception as exc:
        return f"❌ Could not play sound: {exc}"
    finally:
        if we_connected and not st.adhan_playing and vc and vc.is_connected():
            try:
                await vc.disconnect()
            except Exception:
                pass
            st.idle_since = None


class SoundboardView(discord.ui.View):
    """Clickable button grid of soundboard clips from hayat.mp3 and sounds/."""

    def __init__(self, entries: list[tuple[str, str]]) -> None:
        super().__init__(timeout=300)
        for idx, (filename, path) in enumerate(entries[:25]):
            label = os.path.splitext(filename)[0][:80] or filename[:80]
            btn = discord.ui.Button(
                label=label,
                style=discord.ButtonStyle.secondary,
                row=idx // 5,
            )
            btn.callback = self._make_callback(path)
            self.add_item(btn)

    def _make_callback(self, path: str):
        async def _callback(interaction: discord.Interaction) -> None:
            if not interaction.guild:
                return
            user_voice = getattr(interaction.user, "voice", None)
            if not user_voice or not user_voice.channel:
                await interaction.response.send_message(
                    "You must be in a voice channel first.", ephemeral=True
                )
                return
            await interaction.response.defer(ephemeral=True)
            result = await _play_sfx_in_channel(interaction.guild, user_voice.channel, path)
            await interaction.followup.send(result, ephemeral=True)

        return _callback


def _sfx_menu_response() -> tuple[str | None, discord.Embed | None, discord.ui.View | None]:
    """Build the soundboard embed + clickable buttons for all available sound files."""
    entries = _sfx_entries()
    if not entries:
        return "❌ No sounds found in `sounds/` or `hayat.mp3`.", None, None
    lines = [f"`{i}.` `{name}`" for i, (name, _) in enumerate(entries, 1)]
    embed = discord.Embed(
        title="🎛️ Soundboard",
        description="\n".join(lines),
        colour=discord.Colour.teal(),
    )
    note = " (showing first 25 buttons)" if len(entries) > 25 else ""
    embed.set_footer(text=f"Click a button below or use /sfx <name>{note}.")
    return None, embed, SoundboardView(entries)


@bot.command(name="lyrics", aliases=["ly"])
@commands.guild_only()
async def cmd_lyrics(ctx: commands.Context, *, song: str = "") -> None:
    """!lyrics [song] — show lyrics for the current track or a searched song."""
    err, embed = await _lyrics_response(ctx.guild.id, song or None)
    if err:
        await ctx.send(err)
    else:
        await ctx.send(embed=embed)


@bot.command(name="fav", aliases=["favorite", "favorites"])
@commands.guild_only()
async def cmd_fav(ctx: commands.Context, action: str = "list", *, args: str = "") -> None:
    """!fav [list|save|play|delete] — manage and play saved server favorites."""
    act = action.strip().lower()
    if act in ("list", "ls", ""):
        await ctx.send(embed=_fav_list_embed(ctx.guild.id))
        return

    if act == "save":
        parts = args.strip().split(maxsplit=1)
        if not parts:
            await ctx.send("Usage: `!fav save <name> [URL or search]`")
            return
        name = parts[0]
        query = parts[1] if len(parts) > 1 else None
        await ctx.send(_fav_save(ctx.guild.id, name, query))
        return

    if act == "play":
        name = args.strip()
        if not name:
            await ctx.send("Usage: `!fav play <name>`")
            return
        entry = _get_favorites(ctx.guild.id).get(name.casefold())
        if not entry:
            await ctx.send(f"❌ Favorite `{name}` not found. Use `!fav list` to see saved items.")
            return
        vc = await _ensure_voice(ctx)
        if vc:
            await _do_play(ctx.guild, ctx.channel, vc, entry["url"])
        return

    if act in ("delete", "del", "rm", "remove"):
        name = args.strip()
        if not name:
            await ctx.send("Usage: `!fav delete <name>`")
            return
        await ctx.send(_fav_delete(ctx.guild.id, name))
        return

    await ctx.send("Usage: `!fav <list|save|play|delete> ...`")


@bot.command(name="sfx", aliases=["sound", "soundboard"])
@commands.guild_only()
async def cmd_sfx(ctx: commands.Context, *, sound: str = "") -> None:
    """!sfx [name] — open the soundboard or play a clip from sounds/."""
    if not sound.strip():
        err, embed, view = _sfx_menu_response()
        if err:
            await ctx.send(err)
        else:
            await ctx.send(embed=embed, view=view)
        return

    resolved = _resolve_sfx(sound)
    if not resolved:
        await ctx.send(f"❌ Sound `{sound}` not found. Run `!sfx` to see all available sounds.")
        return
    if not ctx.author.voice:
        await ctx.send("You must be in a voice channel first.")
        return
    _, path = resolved
    await ctx.send(await _play_sfx_in_channel(ctx.guild, ctx.author.voice.channel, path))


@bot.command(name="join", aliases=["j", "connect"])
@commands.guild_only()
async def cmd_join(ctx: commands.Context) -> None:
    """!join — make the bot join your current voice channel."""
    existing = ctx.guild.voice_client
    already = bool(
        existing and existing.is_connected()
        and ctx.author.voice and existing.channel == ctx.author.voice.channel
    )
    vc = await _ensure_voice(ctx)
    if vc:
        _gs(ctx.guild.id).idle_since = None
        msg = f"🔊 Already in **{vc.channel.name}**." if already else f"🔊 Joined **{vc.channel.name}**."
        await ctx.send(msg)


@bot.command(name="link")
async def cmd_link(ctx: commands.Context, game: str = "", *, player: str = "") -> None:
    """!link <fortnite|steam> <username_or_url> — link a game account to your profile."""
    if not game or not player.strip():
        await ctx.send("Usage: `!link <fortnite|steam> <username, Steam vanity, or profile URL>`")
        return
    await ctx.send(_set_user_profile(ctx.author.id, game, player))


@bot.command(name="unlink")
async def cmd_unlink(ctx: commands.Context, game: str = "") -> None:
    """!unlink <fortnite|steam> — remove a linked game account."""
    if not game:
        await ctx.send("Usage: `!unlink <fortnite|steam>`")
        return
    await ctx.send(_unlink_user_profile(ctx.author.id, game))


@bot.command(name="profile")
async def cmd_profile(ctx: commands.Context, member: discord.Member | None = None) -> None:
    """!profile [@user] — show linked gaming profiles."""
    await ctx.send(embed=_profile_embed(member or ctx.author))


@bot.command(name="stats")
async def cmd_stats(ctx: commands.Context, game: str = "", *, player: str = "") -> None:
    """!stats <fortnite|steam> [player or @user] — show game stats."""
    if not game:
        await ctx.send("Usage: `!stats <fortnite|steam> [username or @user]`")
        return

    mentioned = ctx.message.mentions[0] if ctx.message.mentions else None
    raw_player = player.strip()
    if mentioned and re.fullmatch(r"<@!?\d+>", raw_player):
        err, embed = await _stats_response(ctx.author, game, user=mentioned)
    else:
        err, embed = await _stats_response(ctx.author, game, player=raw_player or None)

    if err:
        await ctx.send(err)
    else:
        await ctx.send(embed=embed)


@bot.command(name="shop", aliases=["itemshop"])
async def cmd_shop(ctx: commands.Context, *, search: str = "") -> None:
    """!shop [search] — show today's Fortnite Item Shop."""
    err, embed = await _shop_response(search or None)
    if err:
        await ctx.send(err)
    else:
        await ctx.send(embed=embed)


@bot.command(name="help", aliases=["h"])
async def cmd_help(ctx: commands.Context) -> None:
    """!help — show all available commands."""
    embed = discord.Embed(title="🤖 Bot Commands", colour=discord.Colour.blurple())
    embed.add_field(
        name="🎵 Music",
        value=(
            "`!join` — join your voice channel\n"
            "`!play <URL, playlist, or search>` — play or queue track(s)\n"
            "`!pause` / `!resume` / `!skip` / `!stop`\n"
            "`!queue` — view the queue\n"
            "`!nowplaying` — show the current track\n"
            "`!remove <number>` · `!skipto <number>` — manage queue\n"
            "`!volume [0-200]` — get or set volume\n"
            "`!shuffle` — randomise the queue\n"
            "`!loop [off|track|queue]` — set loop mode\n"
            "`!clearqueue` — empty the queue\n"
            "`!lyrics [song]` — show song lyrics\n"
            "`!fav <list|save|play|delete>` — saved favorites"
        ),
        inline=False,
    )
    embed.add_field(
        name="🎮 Gaming",
        value=(
            "`!stats <fortnite|steam> [player|@user]` — view game stats\n"
            "`!link <fortnite|steam> <player>` · `!unlink <game>`\n"
            "`!profile [@user]` — view linked game profiles\n"
            "`!shop [search]` — today's Fortnite Item Shop"
        ),
        inline=False,
    )
    embed.add_field(
        name="✨ Other",
        value=(
            "`!sfx [name]` — soundboard from `sounds/`\n"
            "`!adhan-time [governorate|#channel|on|off]` — configure Adhan\n"
            "`!inspire` — random motivational quote\n"
            "`!cookies` — check YouTube cookie status\n"
            "`!help` — show this message"
        ),
        inline=False,
    )
    embed.set_footer(text="All commands also available as /slash commands.")
    await ctx.send(embed=embed)


# ┌─────────────────────────────────────────────────────────────────────────────┐
# │  Slash commands                                                             │
# └─────────────────────────────────────────────────────────────────────────────┘

async def _ensure_voice_interaction(interaction: discord.Interaction) -> discord.VoiceClient | None:
    """Connect to / move to the invoking interaction user's voice channel (after defer)."""
    user_voice = getattr(interaction.user, "voice", None)
    if not user_voice or not user_voice.channel:
        await interaction.followup.send("You must be in a voice channel first.")
        return None
    vc = interaction.guild.voice_client
    try:
        if vc is None or not vc.is_connected():
            return await user_voice.channel.connect()
        if vc.channel != user_voice.channel:
            await vc.move_to(user_voice.channel)
        return vc
    except Exception as exc:
        await interaction.followup.send(f"Could not join voice channel: {exc}")
        return None


@bot.tree.command(name="join", description="Make the bot join your current voice channel")
@app_commands.guild_only()
async def slash_join(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    existing = interaction.guild.voice_client
    user_voice = getattr(interaction.user, "voice", None)
    already = bool(
        existing and existing.is_connected()
        and user_voice and existing.channel == user_voice.channel
    )
    vc = await _ensure_voice_interaction(interaction)
    if vc:
        _gs(interaction.guild.id).idle_since = None
        msg = f"🔊 Already in **{vc.channel.name}**." if already else f"🔊 Joined **{vc.channel.name}**."
        await interaction.followup.send(msg)


@bot.tree.command(name="play", description="Play or queue a YouTube track (URL or search terms)")
@app_commands.guild_only()
@app_commands.describe(query="YouTube URL or search terms")
async def slash_play(interaction: discord.Interaction, query: str) -> None:
    await interaction.response.defer()
    vc = await _ensure_voice_interaction(interaction)
    if vc:
        await _do_play(interaction.guild, interaction.channel, vc, query, interaction=interaction)


@bot.tree.command(name="skip", description="Skip the current track")
async def slash_skip(interaction: discord.Interaction) -> None:
    vc = interaction.guild.voice_client
    st = _gs(interaction.guild.id)
    if vc and (vc.is_playing() or vc.is_paused()):
        title = st.now_playing["title"] if st.now_playing else "current track"
        _stop_vc(vc)
        await interaction.response.send_message(f"⏭ Skipped **{title}**.")
    else:
        await interaction.response.send_message("Nothing is playing.")


@bot.tree.command(name="pause", description="Pause playback")
async def slash_pause(interaction: discord.Interaction) -> None:
    vc = interaction.guild.voice_client
    if vc and vc.is_playing():
        vc.pause()
        await interaction.response.send_message("⏸ Paused.")
    elif vc and vc.is_paused():
        await interaction.response.send_message("Already paused.")
    else:
        await interaction.response.send_message("Nothing is playing.")


@bot.tree.command(name="resume", description="Resume paused playback")
async def slash_resume(interaction: discord.Interaction) -> None:
    vc = interaction.guild.voice_client
    if vc and vc.is_paused():
        vc.resume()
        await interaction.response.send_message("▶ Resumed.")
    else:
        await interaction.response.send_message("Nothing to resume.")


@bot.tree.command(name="stop", description="Stop playback and disconnect")
async def slash_stop(interaction: discord.Interaction) -> None:
    vc = interaction.guild.voice_client
    if vc:
        _stop_vc(vc)
        await vc.disconnect()
        _reset_guild(interaction.guild.id)
        await interaction.response.send_message("⏹ Stopped and disconnected.")
    else:
        await interaction.response.send_message("I'm not in a voice channel.")


@bot.tree.command(name="queue", description="Show the current queue")
async def slash_queue(interaction: discord.Interaction) -> None:
    st = _gs(interaction.guild.id)
    if not st.now_playing and not st.queue:
        await interaction.response.send_message("The queue is empty.")
        return
    lines: list[str] = []
    if st.now_playing:
        lines.append(f"▶ **Now playing:** {st.now_playing['title']}")
    for i, item in enumerate(st.queue, 1):
        lines.append(f"`{i}.` {item['title']}")
    text = "\n".join(lines)
    if len(text) > 1900:
        text = text[:1900] + "\n…"
    await interaction.response.send_message(text)


@bot.tree.command(name="nowplaying", description="Show what's currently playing")
async def slash_nowplaying(interaction: discord.Interaction) -> None:
    st = _gs(interaction.guild.id)
    vc = interaction.guild.voice_client
    if st.now_playing and vc and (vc.is_playing() or vc.is_paused()):
        state = "⏸ Paused" if vc.is_paused() else "▶ Playing"
        await interaction.response.send_message(
            f"{state}: **{st.now_playing['title']}**\n<{st.now_playing['url']}>"
        )
    else:
        await interaction.response.send_message("Nothing is playing right now.")


@bot.tree.command(name="volume", description="Get or set playback volume (0–200)")
@app_commands.describe(level="Volume level (0–200, default 100)")
async def slash_volume(interaction: discord.Interaction, level: int | None = None) -> None:
    st = _gs(interaction.guild.id)
    if level is None:
        await interaction.response.send_message(
            f"🔊 Current volume: **{int(st.volume * 100)}%**"
        )
        return
    if not 0 <= level <= 200:
        await interaction.response.send_message("Volume must be between 0 and 200.")
        return
    st.volume = level / 100.0
    await interaction.response.send_message(
        f"🔊 Volume set to **{level}%**.\n"
        f"-# Takes effect on the next track."
    )


@bot.tree.command(name="shuffle", description="Shuffle the queue")
async def slash_shuffle(interaction: discord.Interaction) -> None:
    st = _gs(interaction.guild.id)
    if len(st.queue) < 2:
        await interaction.response.send_message("Need at least 2 tracks to shuffle.")
        return
    lst = list(st.queue)
    random.shuffle(lst)
    st.queue = collections.deque(lst)
    await interaction.response.send_message(f"🔀 Shuffled **{len(st.queue)}** tracks.")


@bot.tree.command(name="loop", description="Set the loop mode")
@app_commands.describe(mode="Loop mode")
@app_commands.choices(mode=[
    app_commands.Choice(name="Off",   value="off"),
    app_commands.Choice(name="Track", value="track"),
    app_commands.Choice(name="Queue", value="queue"),
])
async def slash_loop(interaction: discord.Interaction, mode: str) -> None:
    st = _gs(interaction.guild.id)
    st.loop_mode = {m.value: m for m in LoopMode}[mode]
    labels = {
        LoopMode.OFF:   "🔁 Loop **off**.",
        LoopMode.TRACK: "🔂 Looping **current track**.",
        LoopMode.QUEUE: "🔁 Looping **entire queue**.",
    }
    await interaction.response.send_message(labels[st.loop_mode])


@bot.tree.command(name="remove", description="Remove a track from the queue")
@app_commands.guild_only()
@app_commands.describe(position="Queue position number (1, 2, ...)")
async def slash_remove(interaction: discord.Interaction, position: int) -> None:
    await interaction.response.send_message(_remove_from_queue(interaction.guild.id, position))


@bot.tree.command(name="skipto", description="Skip directly to a track in the queue")
@app_commands.guild_only()
@app_commands.describe(position="Queue position number (1, 2, ...)")
async def slash_skipto(interaction: discord.Interaction, position: int) -> None:
    await interaction.response.send_message(_skipto_in_queue(interaction.guild, position))


@bot.tree.command(name="inspire", description="Get a random inspirational quote")
async def slash_inspire(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    await interaction.followup.send(_get_quote())


@bot.tree.command(name="random-events", description="Admin: test or toggle automatic random voice events")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
@app_commands.describe(action="Action to perform")
@app_commands.choices(action=[
    app_commands.Choice(name="test",   value="test"),
    app_commands.Choice(name="toggle", value="toggle"),
])
async def slash_random_events(interaction: discord.Interaction, action: str) -> None:
    if (
        not interaction.guild
        or not isinstance(interaction.user, discord.Member)
        or not interaction.user.guild_permissions.administrator
    ):
        await interaction.response.send_message(
            "❌ Administrator permission required.", ephemeral=True
        )
        return

    if action == "test":
        await interaction.response.defer(ephemeral=True)
        result = await _play_hayat_in_guild(interaction.guild, test_mode=True)
        await interaction.followup.send(result, ephemeral=True)
    else:
        await interaction.response.send_message(
            _toggle_hayat(interaction.guild.id), ephemeral=True
        )


@bot.tree.command(
    name="adhan-time",
    description="View or configure Adhan governorate, channel, and on/off status",
)
@app_commands.guild_only()
@app_commands.describe(
    governorate="Egyptian governorate (leave empty to keep current)",
    channel="Custom text channel for Adhan alerts",
    enabled="Turn Adhan notifications and voice playback on or off",
    reset_channel="Set True to switch Adhan alerts back to automatic channel selection",
)
async def slash_adhan_time(
    interaction:   discord.Interaction,
    governorate:   str | None                 = None,
    channel:       discord.TextChannel | None = None,
    enabled:       bool | None                = None,
    reset_channel: bool                       = False,
) -> None:
    if not interaction.guild:
        await interaction.response.send_message(
            "❌ This command can only be used inside a server.", ephemeral=True
        )
        return

    await interaction.response.defer()
    err, embed = await _adhan_time_response(
        interaction.guild,
        governorate=governorate,
        channel=channel,
        reset_channel=reset_channel,
        enabled=enabled,
    )
    if err:
        await interaction.followup.send(err)
    else:
        await interaction.followup.send(embed=embed)


@slash_adhan_time.autocomplete("governorate")
async def _adhan_gov_autocomplete(
    interaction: discord.Interaction,
    current:     str,
) -> list[app_commands.Choice[str]]:
    q = current.strip().casefold()
    choices: list[app_commands.Choice[str]] = []
    for key, (name_en, name_ar, _, _) in EGYPT_GOVERNORATES.items():
        if not q or q in key.casefold() or q in name_en.casefold() or q in name_ar.casefold():
            choices.append(app_commands.Choice(name=f"{name_en} ({name_ar})", value=key))
        if len(choices) >= 25:
            break
    return choices


@bot.tree.command(name="lyrics", description="Show lyrics for the current track or a searched song")
@app_commands.guild_only()
@app_commands.describe(song="Song name (leave empty to use the currently playing track)")
async def slash_lyrics(interaction: discord.Interaction, song: str | None = None) -> None:
    await interaction.response.defer()
    err, embed = await _lyrics_response(interaction.guild.id, song)
    if err:
        await interaction.followup.send(err)
    else:
        await interaction.followup.send(embed=embed)


@bot.tree.command(name="sfx", description="Open the soundboard or play a clip from sounds/")
@app_commands.guild_only()
@app_commands.describe(sound="Sound clip to play (leave empty to show the soundboard)")
async def slash_sfx(interaction: discord.Interaction, sound: str | None = None) -> None:
    if not sound:
        err, embed, view = _sfx_menu_response()
        if err:
            await interaction.response.send_message(err, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, view=view)
        return

    resolved = _resolve_sfx(sound)
    if not resolved:
        await interaction.response.send_message(
            f"❌ Sound `{sound}` not found. Run `/sfx` with no arguments to see the list.",
            ephemeral=True,
        )
        return
    user_voice = getattr(interaction.user, "voice", None)
    if not user_voice or not user_voice.channel:
        await interaction.response.send_message("You must be in a voice channel first.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)
    _, path = resolved
    result = await _play_sfx_in_channel(interaction.guild, user_voice.channel, path)
    await interaction.followup.send(result, ephemeral=True)


@slash_sfx.autocomplete("sound")
async def _sfx_autocomplete(
    interaction: discord.Interaction,
    current:     str,
) -> list[app_commands.Choice[str]]:
    q = current.strip().casefold()
    choices: list[app_commands.Choice[str]] = []
    for name, _ in _sfx_entries():
        if not q or q in name.casefold():
            choices.append(app_commands.Choice(name=name[:100], value=name[:100]))
        if len(choices) >= 25:
            break
    return choices


fav_group = app_commands.Group(
    name="fav",
    description="Save and play favorite tracks or playlists",
    guild_only=True,
)


async def _fav_autocomplete(
    interaction: discord.Interaction,
    current:     str,
) -> list[app_commands.Choice[str]]:
    if not interaction.guild:
        return []
    q = current.strip().casefold()
    choices: list[app_commands.Choice[str]] = []
    for entry in sorted(_get_favorites(interaction.guild.id).values(), key=lambda e: e["name"].casefold()):
        n = entry["name"]
        if not q or q in n.casefold() or q in entry["title"].casefold():
            label = f"{n} — {entry['title']}"[:100]
            choices.append(app_commands.Choice(name=label, value=n[:100]))
        if len(choices) >= 25:
            break
    return choices


@fav_group.command(name="list", description="List saved favorites")
async def slash_fav_list(interaction: discord.Interaction) -> None:
    await interaction.response.send_message(embed=_fav_list_embed(interaction.guild.id))


@fav_group.command(name="save", description="Save a track/playlist (or the currently playing song)")
@app_commands.describe(name="Short name for this favorite", query="URL or search (leave empty for current song)")
async def slash_fav_save(
    interaction: discord.Interaction,
    name:        str,
    query:       str | None = None,
) -> None:
    await interaction.response.send_message(_fav_save(interaction.guild.id, name, query))


@fav_group.command(name="play", description="Play a saved favorite")
@app_commands.describe(name="Saved favorite name")
@app_commands.autocomplete(name=_fav_autocomplete)
async def slash_fav_play(interaction: discord.Interaction, name: str) -> None:
    entry = _get_favorites(interaction.guild.id).get(name.strip().casefold())
    if not entry:
        await interaction.response.send_message(f"❌ Favorite `{name}` not found.", ephemeral=True)
        return
    await interaction.response.defer()
    vc = await _ensure_voice_interaction(interaction)
    if vc:
        await _do_play(interaction.guild, interaction.channel, vc, entry["url"], interaction=interaction)


@fav_group.command(name="delete", description="Delete a saved favorite")
@app_commands.describe(name="Saved favorite name")
@app_commands.autocomplete(name=_fav_autocomplete)
async def slash_fav_delete(interaction: discord.Interaction, name: str) -> None:
    await interaction.response.send_message(_fav_delete(interaction.guild.id, name))


bot.tree.add_command(fav_group)


GAME_CHOICES = [
    app_commands.Choice(name="Fortnite", value="fortnite"),
    app_commands.Choice(name="Steam",    value="steam"),
]


@bot.tree.command(name="link", description="Link your Fortnite or Steam account to your Discord profile")
@app_commands.describe(game="Game to link", player="Epic username, Steam vanity name, Steam URL, or SteamID64")
@app_commands.choices(game=GAME_CHOICES)
async def slash_link(interaction: discord.Interaction, game: str, player: str) -> None:
    await interaction.response.send_message(
        _set_user_profile(interaction.user.id, game, player), ephemeral=True
    )


@bot.tree.command(name="unlink", description="Unlink a saved game account")
@app_commands.describe(game="Game to unlink")
@app_commands.choices(game=GAME_CHOICES)
async def slash_unlink(interaction: discord.Interaction, game: str) -> None:
    await interaction.response.send_message(
        _unlink_user_profile(interaction.user.id, game), ephemeral=True
    )


@bot.tree.command(name="profile", description="View linked gaming profiles for yourself or a friend")
@app_commands.describe(user="Discord member (leave empty for yourself)")
async def slash_profile(interaction: discord.Interaction, user: discord.User | None = None) -> None:
    await interaction.response.send_message(embed=_profile_embed(user or interaction.user))


@bot.tree.command(name="stats", description="Look up Fortnite or Steam stats")
@app_commands.describe(
    game="Game to look up",
    player="In-game username, Steam URL, or SteamID64 (leave empty to use linked profile)",
    user="Look up a @friend's linked profile",
)
@app_commands.choices(game=GAME_CHOICES)
async def slash_stats(
    interaction: discord.Interaction,
    game:        str,
    player:      str | None          = None,
    user:        discord.User | None = None,
) -> None:
    await interaction.response.defer()
    err, embed = await _stats_response(interaction.user, game, player=player, user=user)
    if err:
        await interaction.followup.send(err)
    else:
        await interaction.followup.send(embed=embed)


@bot.tree.command(name="shop", description="Show today's Fortnite Item Shop")
@app_commands.describe(search="Optional item name to filter by")
async def slash_shop(interaction: discord.Interaction, search: str | None = None) -> None:
    await interaction.response.defer()
    err, embed = await _shop_response(search)
    if err:
        await interaction.followup.send(err)
    else:
        await interaction.followup.send(embed=embed)


@bot.tree.command(name="help", description="Show all available commands")
async def slash_help(interaction: discord.Interaction) -> None:
    embed = discord.Embed(title="🤖 Bot Commands", colour=discord.Colour.blurple())
    embed.add_field(
        name="🎵 Music",
        value=(
            "`/join` — join your voice channel\n"
            "`/play <query>` — play or queue track(s) or a playlist\n"
            "`/pause` · `/resume` · `/skip` · `/stop`\n"
            "`/queue` — view the queue\n"
            "`/nowplaying` — current track info\n"
            "`/remove <position>` · `/skipto <position>` — manage queue\n"
            "`/volume [0-200]` — get or set volume\n"
            "`/shuffle` — randomise the queue\n"
            "`/loop [off|track|queue]` — set loop mode\n"
            "`/lyrics [song]` — show song lyrics\n"
            "`/fav <list|save|play|delete>` — saved favorites"
        ),
        inline=False,
    )
    embed.add_field(
        name="🎮 Gaming",
        value=(
            "`/stats <game> [player] [user]` — Fortnite or Steam stats\n"
            "`/link <game> <player>` · `/unlink <game>`\n"
            "`/profile [user]` — view linked game profiles\n"
            "`/shop [search]` — today's Fortnite Item Shop"
        ),
        inline=False,
    )
    embed.add_field(
        name="✨ Other",
        value=(
            "`/sfx [sound]` — soundboard from `sounds/`\n"
            "`/adhan-time` — configure Adhan governorate, channel, or toggle\n"
            "`/inspire` — motivational quote\n"
            "`/help` — this message"
        ),
        inline=False,
    )
    embed.set_footer(text="All slash commands also available with the ! prefix.")
    await interaction.response.send_message(embed=embed)


# ┌─────────────────────────────────────────────────────────────────────────────┐
# │  Entry point                                                                │
# └─────────────────────────────────────────────────────────────────────────────┘

load_dotenv()
if not os.getenv("TOKEN"):
    load_dotenv(os.path.join(BASE_DIR, "token.env"))

TOKEN = os.getenv("TOKEN")
if not TOKEN:
    raise RuntimeError("TOKEN not set — add it to your .env or token.env file.")


async def _main() -> None:
    """
    Run the bot with automatic gateway reconnection and exponential backoff.

    bot.run() exits on any clean WebSocket close (exit code 0). This loop
    catches that, waits, and reconnects — keeping the process alive indefinitely.
    """
    backoff = 5   # seconds; doubles on each failure, capped at 60

    while True:
        try:
            async with bot:
                await bot.start(TOKEN)
        except discord.ConnectionClosed as exc:
            print(f"[Gateway] Connection closed (code {exc.code}) — reconnecting in {backoff}s…")
        except discord.GatewayNotFound:
            print(f"[Gateway] Gateway not found — reconnecting in {backoff}s…")
        except discord.HTTPException as exc:
            print(f"[Gateway] HTTP error {exc.status} — reconnecting in {backoff}s…")
        except KeyboardInterrupt:
            print("[Gateway] Keyboard interrupt — shutting down.")
            break
        except Exception as exc:
            print(f"[Gateway] Unexpected error: {exc} — reconnecting in {backoff}s…")

        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 60)


asyncio.run(_main())