# Book Upload Helper: gets audiobooks and ebooks ready to share, through a simple page in your browser.
# It looks each book up, warns about anything odd, writes the description and makes the .torrent file.
# It only READS your books: it never moves, renames, changes, deletes or uploads anything, and never visits a tracker.
# Everything it makes goes in its own Finished folder. Works on Windows, Mac and Linux. Needs Python 3.9+ and "mutagen".
import concurrent.futures
import collections, difflib, functools, hashlib, html, importlib.util, io, json, os, platform, posixpath, re, secrets, socket, subprocess, sys, threading, time, urllib.error, urllib.parse, urllib.request, webbrowser, zipfile
import concurrent.futures
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
PARTS = os.path.join(HERE, "Linux parts")                       # only on Linux: the two small parts it needs, because many Linuxes come without a way to add them
PART_FILES = {                                                 # from pypi.org, Python's own library of parts. The long number proves that a download is the right file
    "mutagen": ("47/d8/a29e4e3991765e7ce4ed1f7e4074fe1ba9da03e0048639734de60f9cadb9/mutagen-1.48.1-py3-none-any.whl", "4f077fe87d3fc7fba259aa63d8c026b18382ca6a42ef37c61e16f1b1b5b82fe7"),
    "pymediainfo x86_64": ("61/ea/954c35e413c10771d6f028212f08a1b487fbc5da8ee838c437291848bbaa/pymediainfo-8.0.0-py3-none-manylinux_2_27_x86_64.whl", "d378f552b47a1caa46b573ac2a5a13736e52c0ff71fc9194c252e286df0c97f5"),
    "pymediainfo aarch64": ("c1/89/605c67baf2eff0800a9a06dda501e8b4852c708162e8477432529d4e7078/pymediainfo-8.0.0-py3-none-manylinux_2_27_aarch64.whl", "64077411a8c123936ca5a496b01dcdaf9479f46690508181253012c27922f120")}
if sys.platform == "linux":
    os.umask(0o077)                                            # on a shared computer, nobody else may read the keys saved here
    sys.path.append(PARTS)


def get_part(name):
    """Linux only: fetches a missing part into the "Linux parts" folder. True when it's there."""
    where = PART_FILES.get(name) or PART_FILES.get("%s %s" % (name, platform.machine()))
    if sys.platform != "linux" or not where:
        return False
    try:
        with urllib.request.urlopen("https://files.pythonhosted.org/packages/" + where[0], timeout=60) as a:
            data = a.read(50_000_000)
        if hashlib.sha256(data).hexdigest() != where[1]:
            return False
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            z.extractall(PARTS)
    except (OSError, zipfile.BadZipFile):
        return False
    importlib.invalidate_caches()
    return True


try:
    import mutagen
except ImportError:
    if sys.platform == "linux":
        print("Getting one small part. You only need this the first time...", flush=True)
        if not get_part("mutagen"):
            sys.exit("I couldn't get it. Check that you're online and that this folder isn't read-only, then start Book Upload Helper again.")
        import mutagen
    else:
        sys.exit("One small part is missing. Type this, press Enter, then start Book Upload Helper again:\n\n    %s -m pip install mutagen\n" % os.path.basename(sys.executable))

PRIVATE = os.path.join(HERE, "Private Settings.json")          # holds the tracker address: never share this file
TEMPLATE = os.path.join(HERE, "Template.txt")
NEWS = os.path.join(HERE, "What's New.txt")                     # newest at the top
HOME = "https://github.com/NZShaker/Book-Uploader"               # where newer versions are
HOME_NEWS = "https://raw.githubusercontent.com/NZShaker/Book-Uploader/main/What%27s%20New.txt"
NEWER = []                                                     # what a newer version has that this one doesn't
FINISHED = os.path.join(HERE, "Finished")
HISTORY = os.path.join(HERE, "Uploaded.json")                   # what was sent where, so nothing is sent twice
CHECKED = os.path.join(HERE, "Checked Books.json")              # what was found out about each book, so it isn't read again next time
READY = os.path.join(HERE, "Ready Made Sites")                 # sites that come with their rules filled in. Never holds a key
SITES = os.path.join(HERE, "Sites")                            # one small .py file for each site that can be checked
AUDIO = (".m4b", ".mp3", ".m4a", ".flac", ".aac", ".ogg", ".opus", ".wma")
EBOOK = (".epub", ".mobi", ".azw3", ".azw", ".pdf")
PIC = (".jpg", ".jpeg", ".png")
UNFINISHED = (".!qb", ".part", ".crdownload", ".tmp")
DISC = re.compile(r"(?i)^(cd|disc|disk|part)\s*\d+$")
AI_VOICE = re.compile(r"(?i)virtual voice|ai[- ]narrat|digital(ly)? (voice|narrat)|text[- ]to[- ]speech|synthesi[sz]ed|auto-?narrat")
FIELDS = ("title", "subtitle", "author", "narrator", "series", "released", "publisher", "language", "isbn", "description", "cover")
TOKEN = secrets.token_urlsafe(24)
LOCK = threading.RLock()


class Shared(collections.UserDict):
    """Everybody sees the same values, except the thread that sends a list of books: it gets its own in .mine.d, so picking another site on the page can never change where those books go."""
    def __init__(self, d):
        self.all, self.mine = d, threading.local()

    @property
    def data(self):
        return self.mine.d if hasattr(self.mine, "d") else self.all


def one_at_a_time(f):
    """For the files that two threads may want at the same moment."""
    @functools.wraps(f)
    def run(*a, **k):
        with LOCK:
            return f(*a, **k)
    return run


STATE = Shared({"busy": "", "books": {}, "folder": "", "error": "", "again": 0, "many": None, "pasted": None, "scan": None})
RUN = {"many": None, "state": {}}                              # the list of books that is going up now, or just did
DEFAULTS = {"folder": "", "tracker": "", "source": "", "min_kbps": 0, "site": "", "qbit": "http://127.0.0.1:8080", "icon": "", "news": ""}


# ------------------------------------------------------------------ settings
@one_at_a_time
def settings():
    s = dict(DEFAULTS)
    try:
        with open(PRIVATE, encoding="utf-8") as fh:
            s.update({k: v for k, v in json.load(fh).items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    return s


def news_parts(text):
    out = []
    for t in text.splitlines():
        if t.startswith("- ") and out:
            out[-1][1].append(t[2:].strip()[:400])
        elif re.match(r"\d", t):                                # a date starts a new part
            out.append((t.strip()[:80], []))
    return [x for x in out if x[1]]


def news():
    """What's New.txt as [(heading, [lines])], newest first. Trouble with it never stops anything."""
    try:
        with open(NEWS, encoding="utf-8-sig") as fh:
            return news_parts(fh.read())
    except (OSError, ValueError):
        return []


def look_for_newer():
    """Reads the public What's New.txt once at the start. Nothing about the person or the books is sent, and nothing is downloaded or changed."""
    try:
        there, mine = news_parts(fetch(HOME_NEWS, 200_000).decode("utf-8-sig")), [h for h, _ in news()]
        heads = [h for h, _ in there]
        NEWER[:] = there[:heads.index(mine[0])][:5] if mine and mine[0] in heads else []      # not in their list: this one is the newer one
    except Exception:                                          # offline, or the page is gone: say nothing
        NEWER[:] = []


def unseen_news():
    """What changed since the person last pressed OK. Nothing for somebody who has only just started."""
    all_news, seen = news(), settings()["news"]
    if not all_news or not os.path.exists(PRIVATE):
        return []
    heads = [h for h, _ in all_news]
    return all_news[:heads.index(seen) if seen in heads else 1]


@one_at_a_time
def save_settings(new):
    s = settings()
    if not os.path.exists(PRIVATE) and news():                 # everything is new to a new person, so there is nothing to tell
        s["news"] = news()[0][0]
    s.update({k: v for k, v in new.items() if k in DEFAULTS})
    with open(PRIVATE + ".new", "w", encoding="utf-8") as fh:
        json.dump(s, fh, indent=1)
    os.replace(PRIVATE + ".new", PRIVATE)


# ------------------------------------------------------------------ the icon on the desktop (Windows only)
def desktop_icon():
    """Where the icon goes, or "" when there is no desktop to put it on."""
    if os.name != "nt" or not os.path.isfile(os.path.join(HERE, "Book Upload Helper.ico")):
        return ""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            desk = os.path.expandvars(winreg.QueryValueEx(k, "Desktop")[0])      # it isn't always in the usual place, for example with OneDrive
    except OSError:
        return ""
    return os.path.join(desk, "Book Upload Helper.lnk") if os.path.isdir(desk) else ""


def add_icon():
    where = desktop_icon()
    if not where:
        raise ValueError("I can't find your desktop.")
    if not os.path.exists(where):                              # never replace something that is already there
        make = "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:BUH_LINK); $s.TargetPath = Join-Path $env:BUH_HERE 'Start Book Upload Helper.bat'; $s.WorkingDirectory = $env:BUH_HERE; $s.IconLocation = (Join-Path $env:BUH_HERE 'Book Upload Helper.ico') + ',0'; $s.Save()"
        try:
            subprocess.run(["powershell", "-NoProfile", "-Command", make], env=dict(os.environ, BUH_LINK=where, BUH_HERE=HERE), capture_output=True, timeout=60, creationflags=0x08000000)
        except (OSError, subprocess.TimeoutExpired):
            pass
    if not os.path.exists(where):
        raise ValueError("I couldn't put the icon there. You can still start it with Start Book Upload Helper.bat.")


# ------------------------------------------------------------------ names
def norm(t):
    t = html.unescape(t or "").replace("\ua789", ":").replace("&", " and ").lower()
    t = re.sub(r"['\u2019]", "", t)
    t = re.sub(r"\((un)?abridged\)|\{.*?\}|\[.*?\]", " ", t)
    return " ".join(re.sub(r"[^\w]+", " ", t).split())


def alike(a, b):
    a, b = norm(a), norm(b)
    return 0.0 if not a or not b else 1.0 if a == b else difflib.SequenceMatcher(None, a, b).ratio()


def same_person(a, names):
    names = [re.sub(r"\s+[-\u2013\u2014]\s+[a-z].*$", "", n or "", flags=re.I) for n in names]      # "Jane Doe - editor" is Jane Doe
    return any(n and (alike(a, n) >= 0.8 or " %s " % norm(n) in " %s " % norm(a)) for n in names)


def split_name(name):
    """Author and title from a folder or file name such as 'Author - Title (2020) {64k}'. Author is '' when unsure."""
    t = re.sub(r"\{.*?\}|\[.*?\]|\(.*?\)", " ", name.replace("\ua789", ":").replace("_", " "))
    parts = [" ".join(p.split()) for p in re.split(r"\s+-\s+", t)]
    parts = [p for p in parts if p and not re.fullmatch(r"[A-Z]{0,4}-?\d{1,4}(\.\d+)?", p)]
    if len(parts) == 2:
        return parts[0], parts[1]
    return "", parts[-1] if parts else name


def safe(s, n=110):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", s or "").strip(" .")[:n].strip(" .") or "book"


def hm(m):
    m = round(m or 0)
    return "%d hours %02d minutes" % (m // 60, m % 60) if m >= 60 else "%d minutes" % m


# ------------------------------------------------------------------ finding books
def files_of(book):
    if os.path.isfile(book):
        return [book]
    out = []
    for r, ds, fs in os.walk(book):
        ds.sort()
        out += [os.path.join(r, f) for f in sorted(fs)]
    return out


def is_one_book(files):
    """The person picked a book's own folder: one audio file, or MP3 tracks of the same album."""
    if len(files) == 1:
        return files[0].lower().endswith(AUDIO)
    if not files or not all(f.lower().endswith(".mp3") for f in files):
        return False
    if len(files) >= 5 and sum(os.path.getsize(f) for f in files) / len(files) < 40_000_000:      # many small tracks
        return True
    try:                                                       # three tracks tell enough, reading them all is slow
        albums = {((mutagen.File(f, easy=True) or {}).get("album") or [""])[0] for f in (files[0], files[len(files) // 2], files[-1])}
    except Exception:
        return False
    return len(albums) == 1 and "" not in albums


NOT_BOOKS = ("lost+found", "system volume information", "recycler", "found.000")      # the computer's own folders on a drive, often locked


def find_books(root):
    kids = sorted(os.scandir(root), key=lambda e: e.name.lower())
    if not any(k.is_dir() for k in kids) and is_one_book([k.path for k in kids if k.is_file() and k.name.lower().endswith(AUDIO + EBOOK)]):
        return [root]
    out = [k.path for k in kids if k.is_file() and k.name.lower().endswith(AUDIO + EBOOK)]
    for k in kids:
        if k.is_dir() and not k.name.startswith((".", "$")) and k.name.lower() not in NOT_BOOKS:
            out += book_folder(k.path)
    return out


def book_folder(d):
    """One book, or a folder of book folders (an author or series folder)."""
    try:
        kids = list(os.scandir(d))
    except OSError:                                            # locked: it goes in the list, so the person sees it wasn't checked
        return [d]
    subs = [k for k in kids if k.is_dir()]
    media = [k for k in kids if k.is_file() and k.name.lower().endswith(AUDIO + EBOOK + UNFINISHED)]
    if media or not subs or all(DISC.match(s.name) for s in subs):
        return [d]
    return [b for s in sorted(subs, key=lambda e: e.name.lower()) for b in book_folder(s.path)]


# ------------------------------------------------------------------ reading the files
CONVERTED = re.compile(r"(?i)sound ?taxi|tunebite|easy cd-da converter|fre:ac|\bfaac\b|online media technologies|freemake|format ?factory|xilisoft|\bconverted (?:to|from|with) \W?(?:mp3|m4a|m4b|aac|flac|wma|ogg|wav|aax?)\b")


def real_rate(said, size, seconds):
    """Some files say 128 kbps and are really 71. The size and the length can't be wrong about that. A wildly different answer means the length is wrong, so then the file is believed."""
    real = size * 8 / seconds / 1000 if seconds > 0 else 0
    return real if said and real and (real < said * 0.93 or said * 1.1 < real < said * 1.6) else said


def tags_of(path):
    f = mutagen.File(path)
    if f is None:
        raise ValueError("not audio")
    t = f.tags or {}

    def get(*keys):
        for k in keys:
            try:
                v = t.get(k)
            except (KeyError, ValueError):
                v = None
            if v:
                v = getattr(v, "text", v)
                v = v[0] if isinstance(v, (list, tuple)) else v
                v = v.decode("utf-8", "replace") if isinstance(v, bytes) else v
                if str(v).strip():
                    return str(v).strip()
        return ""
    free = "----:com.apple.iTunes:"
    pictures = sum(len(getattr(v, "data", b"")) for k, v in t.items() if str(k).startswith("APIC")) + sum(len(c) for c in t.get("covr") or []) if hasattr(t, "items") and not isinstance(t, list) else 0
    pictures += sum(len(p.data) for p in getattr(f, "pictures", None) or [])
    notes = " / ".join(str(v)[:3000] for k, v in t.items() if str(k) in ("\xa9too", "\xa9cmt", "TSSE", "TENC", "encoder", "comment") or str(k).startswith("COMM")) if hasattr(t, "items") else ""
    tool = CONVERTED.search(notes)
    return {"title": get("\xa9alb", "TALB", "album") or get("\xa9nam", "TIT2", "title"),
            "author": get("aART", "\xa9ART", "TPE2", "TPE1", "albumartist", "artist"),
            "narrator": get("\xa9wrt", "TCOM", "composer", free + "NARRATOR", "narrator", "TXXX:NARRATOR"),
            "asin": get(free + "AUDIBLE_ASIN", free + "ASIN", "TXXX:AUDIBLE_ASIN", "TXXX:ASIN", "asin", "CDEK"),
            "seconds": float(getattr(f.info, "length", 0) or 0), "kbps": real_rate((getattr(f.info, "bitrate", 0) or 0) / 1000, os.path.getsize(path) - pictures, float(getattr(f.info, "length", 0) or 0)), "tool": tool[0] if tool else "",
            "pic": bool(t.get("covr") if hasattr(t, "get") else False) or any(str(k).startswith("APIC") for k in t.keys()) or bool(getattr(f, "pictures", None))}


def read_audio(files, r, floor):
    tags = []
    for f in files:
        try:
            t = tags_of(f)
        except Exception:                                      # one unreadable file must be reported, not stop the rest
            r["hard"].append("I can't read %s. It may be damaged." % os.path.basename(f))
            continue
        if t["seconds"] <= 0:
            r["hard"].append("%s has no playable length. It may be damaged." % os.path.basename(f))
        tags.append(t)
    if not tags:
        return
    t = tags[0]
    a, title = split_name(r["name"])
    r["title"], r["author"], r["asin"] = t["title"] or title, t["author"] or a, t["asin"]
    r["file_title"] = t["title"]
    r["title"] = re.sub(r"(?i)^\s*(unabridged\s+)?audio\s?book\s*[:-]\s*(?=\S)", "", r["title"])
    r["name_title"] = title if a else ""                       # some files have the series or nothing useful as their title
    r["name_author"] = a                                       # some files put the narrator where the author belongs
    r["file_narrator"], r["pic"] = t["narrator"], any(x["pic"] for x in tags)
    r["minutes"], r["kbps"] = sum(x["seconds"] for x in tags) / 60, round(sum(x["kbps"] * x["seconds"] for x in tags) / sum(x["seconds"] for x in tags)) if sum(x["seconds"] for x in tags) > 0 else 0
    r["sound"], tool = SOUND, next((x["tool"] for x in tags if x.get("tool")), "")
    if tool:
        r["file"].append('A note in the file says "%s", so it went through a converter. It may have been compressed a second time, and many sites don\'t take that. Best to skip it, unless you know it was made straight from the CDs.' % tool)
    if floor and r["kbps"] < floor * 0.95:                     # a "64 kbps" file often measures 62 or 63
        r["file"].append("Low quality: this is %d kbps and the lowest you allow is %d." % (r["kbps"], floor))
    if len([f for f in files if f.lower().endswith(".m4b")]) > 1 and len({norm(x["title"]) for x in tags}) > 1:
        r["file"].append("This looks like more than one book in the same folder. Please look at it by hand.")
    nums = [int(m[1]) for m in (re.match(r"\s*(\d{1,3})\b", os.path.basename(f)) for f in files) if m]
    if len(files) > 2 and len(nums) == len(files) == len(set(nums)):
        gaps = sorted(set(range(min(nums), max(nums) + 1)) - set(nums))
        if gaps:
            r["file"].append("Some part numbers are missing: %s." % ", ".join(map(str, gaps[:10])))


FONTS_ONLY = ("http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC")      # hidden fonts are normal, the book still opens
SOMEONES = re.compile(r"(?i)\b(?:this (?:e-?)?(?:book|copy|edition) (?:belongs|(?:is|was) (?:licen[sc]ed|sold|issued)) to(?! you\b| the\b)|(?:purchased|bought|ordered|downloaded) by(?! you\b| the\b)|order (?:number|no\.?|id)\W{0,3}\w*\d{5})")


def epub_part(opf, href):
    """A file named inside the book's own list, as it's called in the zip."""
    return posixpath.normpath(posixpath.join(posixpath.dirname(opf), urllib.parse.unquote(href.split("#")[0])))


def epub_problems(z, opf, root):
    """Chapters that are missing, and a page with a buyer's name on it."""
    out, have = [], set(z.namelist())
    items = {i.get("id"): epub_part(opf, i.get("href") or "") for i in root.iterfind(".//{*}manifest/{*}item")}
    pages = [items.get(i.get("idref")) for i in root.iterfind(".//{*}spine/{*}itemref")]
    gone = [p for p in pages if p not in have]
    if gone or not pages:
        out.append("Part of this ebook is missing inside the file. Open it and see if it's all there.")
    for p in pages:
        if p in have and z.getinfo(p).file_size < 60000:
            text = plain(z.read(p).decode("utf-8", "replace"))
            if len(text) < 3000 and SOMEONES.search(text):      # only short pages: a story may say "bought by" too
                out.append("There may be a buyer's name or order number in this ebook. Open it and look. If there is, don't share it.")
                break
    return out


def epub_cover(path):
    """The cover picture from inside the EPUB, or nothing."""
    try:
        with zipfile.ZipFile(path) as z:
            opf = ET.fromstring(z.read("META-INF/container.xml")).find(".//{*}rootfile").get("full-path")
            root = ET.fromstring(z.read(opf))
            ids = [m.get("content") for m in root.iterfind(".//{*}meta") if m.get("name") == "cover"]
            names = [epub_part(opf, i.get("href") or "") for i in root.iterfind(".//{*}manifest/{*}item") if "cover-image" in (i.get("properties") or "").split() or i.get("id") in ids]
            names += [n for n in z.namelist() if re.search(r"(?i)cover[^/]*\.(jpe?g|png)$", n)]
            for n in names:
                if re.search(r"(?i)\.(jpe?g|png)$", n) and n in z.namelist():
                    return z.read(n)
    except (OSError, KeyError, AttributeError, zipfile.BadZipFile, ET.ParseError):
        pass
    return b""


def read_ebook(files, r):
    r["author"], r["title"] = split_name(r["name"])
    if len({norm(os.path.splitext(os.path.basename(f))[0]) for f in files}) > 1:
        r["file"].append("There is more than one ebook in this folder. Please look at it by hand.")
    epub = next((f for f in files if f.lower().endswith(".epub")), None)
    if not epub:
        r["file"].append("I can only look inside EPUB files, so please open this one and check it by hand.")
        return
    try:
        with zipfile.ZipFile(epub) as z:
            if z.testzip():
                raise zipfile.BadZipFile
            if "META-INF/rights.xml" in z.namelist():
                r["hard"].append("This ebook is copy-locked, so other people couldn't open it.")
            elif "META-INF/encryption.xml" in z.namelist() and any(e.get("Algorithm") not in FONTS_ONLY for e in ET.fromstring(z.read("META-INF/encryption.xml")).iterfind(".//{*}EncryptedData/{*}EncryptionMethod")):
                r["hard"].append("This ebook is copy-locked, so other people couldn't open it.")
            opf = ET.fromstring(z.read("META-INF/container.xml")).find(".//{*}rootfile").get("full-path")
            raw = z.read(opf)
            root = ET.fromstring(raw)
            r["file"] += epub_problems(z, opf, root)
            r["pic"] = bool(epub_cover(epub))
    except (OSError, KeyError, AttributeError, zipfile.BadZipFile, ET.ParseError):
        r["hard"].append("I can't open this EPUB. It may be damaged.")
        return

    def dc(tag):
        return [(e.text or "").strip() for e in root.iter("{http://purl.org/dc/elements/1.1/}" + tag) if (e.text or "").strip()]
    r["title"], r["author"] = (dc("title") or [r["title"]])[0], ", ".join(re.sub(r"^([^\s,]+),\s*([^,]+)$", r"\2 \1", a) for a in dc("creator")) or r["author"]      # Hill, Loretta is Loretta Hill
    isbn = next((m[0] for m in (re.search(r"97[89]\d{10}", x.replace("-", "")) for x in dc("identifier")) if m), "")
    r["inside"] = {"language": ", ".join(dc("language")), "publisher": ", ".join(dc("publisher")), "isbn": isbn, "description": plain((dc("description") or [""])[0])}


def plain(t):
    t = re.sub(r"(?i)<br\s*/?>|</p>", "\n", t or "")
    return re.sub(r"\n{3,}", "\n\n", html.unescape(re.sub(r"<[^>]+>", "", t))).strip()


# ------------------------------------------------------------------ looking books up
_net, _last = threading.Lock(), [0.0]


def fetch(url, limit=20_000_000):
    with _net:                                                 # never faster than one request a second
        time.sleep(max(0, 1 - (time.time() - _last[0])))
        _last[0] = time.time()
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "BookHelper/1.0"}), timeout=25) as a:
            return a.read(limit)


def get_json(url, **q):
    return json.loads(fetch(url + "?" + urllib.parse.urlencode(q)))


def audible(title, author, asin):
    out, errors = [], 0
    groups = "contributors,product_desc,product_extended_attrs,product_attrs,media,series,category_ladders"
    for store in ("com", "co.uk", "com.au", "ca"):
        base = "https://api.audible.%s/1.0/catalog/products" % store
        q = {"response_groups": groups, "image_sizes": "500,1024"}
        try:
            items = []
            if re.fullmatch(r"[A-Z0-9]{10}", asin or ""):
                items = [get_json(base + "/" + asin, **q).get("product") or {}]
            if not items or not items[0].get("title"):
                items = get_json(base, num_results=15, keywords=(title + " " + author).strip(), **q).get("products") or []
        except (OSError, ValueError):
            errors += 1
            continue
        for p in items:
            names = [a["name"] for a in p.get("authors") or [] if a.get("name")]
            pics = p.get("product_images") or {}
            if p.get("title"):
                out.append({"from": "Audible", "exact": bool(asin) and p.get("asin") == asin, "title": p["title"], "subtitle": p.get("subtitle") or "", "author": ", ".join(names), "names": names,
                            "narrator": ", ".join(n["name"] for n in p.get("narrators") or [] if n.get("name")), "minutes": p.get("runtime_length_min") or 0,
                            "series": ", ".join("%s%s" % (s.get("title"), " #" + s["sequence"] if s.get("sequence") else "") for s in p.get("series") or []),
                            "released": p.get("release_date") or "", "publisher": p.get("publisher_name") or "", "language": (p.get("language") or "").title(), "isbn": "", "asin": p.get("asin") or "",
                            "description": plain(p.get("publisher_summary") or p.get("merchandising_summary")), "cover": pics.get("1024") or pics.get("500") or "", "ai": bool(p.get("is_vvab")), "abridged": str(p.get("format_type")).lower() == "abridged",
                            "genres": sorted({x["name"] for g in p.get("category_ladders") or [] for x in g.get("ladder") or [] if x.get("name")})})
        if any(good(c, title, author) for c in out):
            break
    return out, errors == 4


def apple(title, author, isbn):
    """Apple Books, through its open search. It only lists ebooks here, with the story and a big cover."""
    out = []
    for store in ("us", "au", "gb"):
        d = get_json("https://itunes.apple.com/lookup", isbn=isbn, country=store) if isbn else get_json("https://itunes.apple.com/search", term=(title + " " + author).strip(), entity="ebook", limit=10, country=store)
        for x in d.get("results") or []:
            if x.get("kind") == "ebook" and x.get("trackName"):
                names = [n.strip() for n in re.split(r"\s*(?:,|&)\s*", x.get("artistName") or "") if n.strip()]
                out.append({"from": "Apple Books", "title": x["trackName"], "subtitle": "", "author": ", ".join(names), "names": names, "released": str(x.get("releaseDate") or "")[:10], "publisher": "", "language": "", "isbn": isbn,
                            "description": plain(x.get("description")), "cover": re.sub(r"/\d+x\d+bb\.", "/1000x1000bb.", x.get("artworkUrl100") or "")})
        if any(good(c, title, author) for c in out):
            break
    return out


def google(title, author, isbn):
    q = "isbn:" + isbn if isbn else 'intitle:"%s"' % title + (' inauthor:"%s"' % author if author else "")
    out = []
    for x in get_json("https://www.googleapis.com/books/v1/volumes", q=q, maxResults=10).get("items") or []:
        v = x.get("volumeInfo") or {}
        ids = {i.get("type"): i.get("identifier") for i in v.get("industryIdentifiers") or []}
        if v.get("title"):
            out.append({"from": "Google Books", "title": v["title"], "subtitle": v.get("subtitle", ""), "author": ", ".join(v.get("authors") or []), "names": v.get("authors") or [], "released": v.get("publishedDate", ""),
                        "publisher": v.get("publisher", ""), "language": v.get("language", ""), "isbn": ids.get("ISBN_13", ""), "description": plain(v.get("description")),
                        "cover": (v.get("imageLinks") or {}).get("thumbnail", "").replace("http://", "https://")})
    return out


def openlibrary(title, author, isbn):
    q = {"isbn": isbn} if isbn else {k: v for k, v in (("title", title), ("author", author)) if v}
    d = get_json("https://openlibrary.org/search.json", limit=10, fields="title,subtitle,author_name,first_publish_year,cover_i", **q)
    return [{"from": "Open Library", "title": x["title"], "subtitle": x.get("subtitle", ""), "author": ", ".join(x.get("author_name") or []), "names": x.get("author_name") or [],
             "released": str(x.get("first_publish_year") or ""), "publisher": "", "language": "", "isbn": isbn, "description": "",
             "cover": "https://covers.openlibrary.org/b/id/%s-L.jpg" % x["cover_i"] if x.get("cover_i") else ""} for x in d.get("docs") or [] if x.get("title")]


def good(c, title, author, also=""):
    main = re.sub(r"(?i)\s*:\s*an?\s.*\b(novel|novella|thriller|mystery|story)\b.*$", "", c["title"])      # "The Innocent: A Novel" is The Innocent
    score = max(alike(title, c["title"]), alike(title, main), alike(title, without_brand(c["title"])), alike(title, c["title"] + " " + c["subtitle"]), alike(split_name(title)[1], c["title"]))
    return c.get("exact") or (score >= 0.85 and (not author or same_person(author, c["names"]) or (also and same_person(also, c["names"]))))


WRITERS = {"Q36180", "Q482980", "Q6625963", "Q18844224", "Q4853732", "Q15980158", "Q12144794", "Q11774202", "Q49757"}      # writer, author, novelist and so on, as Wikidata numbers them
WEBSITES = {}                                                  # author: website, so each one is only looked up once


def website_of(author):
    """The author's own website from Wikidata, or "" when it isn't listed or two writers share the name."""
    same = lambda t: re.sub(r"[\W_]", "", t.lower())           # W.E.B. Griffin is W. E. B. Griffin
    if same(author) not in WEBSITES:
        ids = [x["id"] for x in get_json("https://www.wikidata.org/w/api.php", action="wbsearchentities", search=author, language="en", type="item", limit=10, format="json")["search"]]
        found = get_json("https://www.wikidata.org/w/api.php", action="wbgetentities", ids="|".join(ids), props="claims|labels|aliases", languages="en", format="json")["entities"] if ids else {}
        people = []
        for e in found.values():
            names = [x["value"] for x in list(e.get("labels", {}).values()) + e.get("aliases", {}).get("en", [])]
            facts = lambda p: [x for x in e.get("claims", {}).get(p, []) if x.get("rank") != "deprecated" and x["mainsnak"].get("datavalue")]
            if same(author) in map(same, names) and WRITERS & {x["mainsnak"]["datavalue"]["value"]["id"] for x in facts("P106")}:
                sites = sorted((x for x in facts("P856") if "P582" not in x.get("qualifiers", {})), key=lambda x: x["rank"] != "preferred")
                people.append(sites[0]["mainsnak"]["datavalue"]["value"] if sites else "")
        WEBSITES[same(author)] = people[0] if len(people) == 1 else ""
    return WEBSITES[same(author)]


def where_to_check(r):
    """The author's website if it's known and still there, otherwise a web search."""
    author = re.split(r"\s*[,;&]\s*|\s+and\s+", r["details"].get("author") or r.get("author") or "")[0].strip()
    try:
        link = urllib.parse.urlsplit(website_of(author)) if author else None
        if link and link.scheme in ("http", "https") and re.search(r"\.[a-z-]{2,}$", link.hostname or ""):
            socket.create_connection((link.hostname, 443 if link.scheme == "https" else 80), timeout=6).close()
            return urllib.parse.quote(link.geturl(), safe=":/?#[]@!$&'()*+,;=%~")
    except (OSError, ValueError, KeyError, TypeError):         # not listed, busy or gone: a search always works
        pass
    return "https://www.google.com/search?" + urllib.parse.urlencode({"q": '"%s" author official website %s' % (author, r["details"].get("title") or r.get("title") or "")})


def look_up(r):
    """Tries the title as written, then without a (Series) ending or a leading book number ('61 Hours' is tried whole first)."""
    whole, kept = r["title"], []
    for title in dict.fromkeys((whole, r.get("name_title") or whole, re.sub(r"\s*[(\[{][^)\]}]*[)\]}]\s*$", "", whole), re.sub(r"^\s*(book\s*)?\d{1,3}(\.\d+)?\s*[-.:]?\s+(?=\S)", "", whole, flags=re.I))):
        if title.strip():
            r["title"] = title.strip()
            look_up_one(r)
            c = r["choices"][r["pick"]] if r["pick"] is not None else None
            if c and (not r["minutes"] or not c.get("minutes") or length_ok(r, c)):
                return                                         # found, and the length fits too. Otherwise another way of writing the title may find the right edition
            kept.append((r["choices"], r["down"], r["title"], r["pick"]))
    best = max(kept, key=lambda k: (k[3] is not None, len(k[0])))
    if best[3] is None and not r["down"]:
        tried, more = {norm(k[2]) for k in kept}, []
        facts = lambda: by_facts(r, [c for k in kept + more for c in k[0]], [k[2] for k in kept + more]) if r["kind"] == "Audiobook" else None
        n = facts()
        for title in title_guesses(r, whole):
            if not n and norm(title) not in tried and len(more) < 4:
                tried.add(norm(title))
                r["title"] = title
                look_up_one(r)
                c = r["choices"][r["pick"]] if r["pick"] is not None else None
                if c and r["minutes"] and c.get("minutes") and length_ok(r, c):
                    return
                more.append((r["choices"], r["down"], title, None))
                n = facts()
        if n:
            r["choices"], r["down"], r["title"] = [n], False, n["title"]
            return choose(r, 0)
        if not best[0] and more:
            best = max(more, key=lambda k: len(k[0]))
    r["choices"], r["down"], r["title"], pick = best
    choose(r, pick)


def title_guesses(r, whole):
    """Other ways to read a messy name: "30 Audiobook: Theodore Boone 03 : The Accused" may be The Accused."""
    out = []
    for t in (whole, r["name"]):
        t = re.sub(r"\{.*?\}|\[.*?\]|\(.*?\)", " ", t.replace("\ua789", ":").replace("_", " "))
        t = re.sub(r"(?i)^\s*(\d{1,3}\s+)?(unabridged\s+)?audio\s?book\s*[:-]\s*", "", t)
        t = re.sub(r"(?i)\s+[-,:]?\s*(performed|read|narrated) by\b.*$", "", t)
        for p in re.split(r"\s+-\s*|\s*-\s+|\s*:\s+", t):
            p = re.sub(r"^\s*((19|20)\d\d|\d{1,3}(\.\d+)?)\s*[-.]?\s+(?=\S)", "", p.strip())
            p = re.sub(r"\s+(19|20)\d\d$", "", p).strip()
            if not p or re.search(r"(?i)\b(book|series|vol|volume)\b[\s.#]*[\d.]*$|\s\d{1,3}(\.\d+)?$", p) or same_person(p, [r["author"], r.get("name_author", "")]):
                continue                                       # only the series, or the author
            m = re.match(r".*?\s\d{1,2}(?:\.\d+)?\s+(\D{4,})$", p)      # Rockton 02 A Darkness Absolute
            out += [m[1].strip(), p] if m else [p]
    return list(dict.fromkeys(out))


def by_facts(r, choices, titles):
    """The author in the file is wrong or missing, but the title and the length fit, and the reader, author or series is in the name. Only when just one recording fits."""
    said = " %s " % norm(" ".join(re.sub(r"[\[\](){}]", " ", r.get(k) or "") for k in ("name", "file_title", "author", "file_narrator")))
    within = lambda t: bool(norm(t)) and " %s " % norm(t) in said
    fit = []
    for c in choices:
        parts = [c["title"], without_brand(c["title"]), c["title"] + " " + c["subtitle"], without_series(c["title"], c["series"])] + re.split(r"\s*:\s+", c["title"])[1:]
        series = [re.sub(r"(?i)^\s*(an?|the)\s+|\s*#.*$|\s+(novels?|series|books?|thrillers?)\b.*$", "", s) for s in c["series"].split(",")]
        people = [re.sub(r"\s+[-\u2013\u2014]\s+.*$", "", n) for n in c["names"] + c["narrator"].split(",")]
        if (r["minutes"] and c["minutes"] and abs(r["minutes"] - c["minutes"]) <= (1.5 if r["minutes"] >= 60 else 1) and any(alike(t, p) >= 0.9 for t in titles for p in parts)
                and (any(within(p) for p in people) or any(len(words(s)) > 1 and within(s) for s in series) or (r.get("name_author") and " %s " % norm(r["name_author"]) in " %s " % norm(c["title"])))):
            fit.append(c)
    fit.sort(key=lambda c: abs(r["minutes"] - c["minutes"]))
    one = fit and all(alike(fit[0]["narrator"], c["narrator"]) >= 0.8 and alike(without_brand(fit[0]["title"]), without_brand(c["title"])) >= 0.8 for c in fit)
    return fit[0] if one else None


def look_up_one(r):
    title, author, also = r["title"], r["author"], r.get("name_author", "")
    r["choices"], r["pick"], r["down"] = [], None, False
    found = []
    if r["kind"] == "Audiobook":
        found, r["down"] = audible(title, author, r.get("asin"))
    else:
        isbn, fails = r.get("inside", {}).get("isbn", ""), 0
        for source in (apple, google, openlibrary):
            for i in ([isbn, ""] if isbn else [""]):
                try:
                    found += source(title, author, i)
                except (OSError, ValueError):
                    fails += 1
                    break
                if any(good(c, title, author) for c in found):
                    break
            if any(good(c, title, author) for c in found):
                break
        r["down"] = fails == 3
    seen, keep = set(), []
    for c in sorted(found, key=lambda c: (not good(c, title, author, also), abs((c.get("minutes") or 0) - r["minutes"]) if r["minutes"] else 0, -alike(title, c["title"]))):
        key = (norm(c["title"]), norm(c["author"]), norm(c.get("narrator")), c.get("minutes"))
        if key not in seen and (good(c, title, author, also) or alike(title, c["title"]) >= 0.5):
            seen.add(key)
            keep.append(c)
    r["choices"] = keep[:6]
    sure = [i for i, c in enumerate(r["choices"]) if good(c, title, author, also)]
    if sure and author:                                        # found it, so other authors' books are only clutter
        r["choices"] = [c for c in r["choices"] if good(c, title, author, also) or same_person(author, c["names"])]
        sure = [i for i, c in enumerate(r["choices"]) if good(c, title, author, also)]
    fits = [i for i in sure if not r["minutes"] or not r["choices"][i].get("minutes") or length_ok(r, r["choices"][i])]
    close = [i for i in fits if r["minutes"] >= 120 and abs(r["minutes"] - (r["choices"][i].get("minutes") or 0)) <= 1.5]      # right to the minute says more than nearly right
    fits = close or fits
    same = {(norm(r["choices"][i]["title"]), norm(r["choices"][i].get("narrator"))) for i in fits}      # the same recording listed twice: take the closest length
    if author and (len(sure) == 1 or len(same) == 1 or (r["kind"] == "Ebook" and sure) or (sure and r["choices"][sure[0]].get("exact"))):
        choose(r, (fits or sure)[0])
    else:
        choose(r, None)


# ------------------------------------------------------------------ is it already on a site? (only searches, never uploads)
NOT_TITLE = re.compile(r"(19|20)\d\d|\d+k|\d+kbps|kbps|m4b|mp3|m4a|flac|aac|epub|mobi|azw3|pdf|audiobook|ebook|retail|abridged|english")
SMALL = {"a", "an", "the", "of", "and", "in", "to", "unabridged"}
OTHER_LANGUAGE = re.compile(r"(?i)[ ._-](german|french|spanish|italian|dutch|danish|swedish|norwegian|finnish|polish|czech|estonian|portuguese|russian)[ ._-]")
SITE = Shared({"name": "", "search": None, "key": "", "pause": 2, "last": 0.0, "authors": False, "rules": {}, "file": None})


def site_names():
    try:
        return sorted({os.path.splitext(f)[0] for f in os.listdir(SITES) if f.endswith((".py", ".site"))}, key=str.lower)
    except OSError:
        return []


def key_file(name):
    return os.path.join(SITES, name + " key.txt")


def site_rules(name):
    """The site's rules from 'Sites/<name> rules.json': the pasted text, and the few rules that can be checked."""
    r = {"text": "", "kbps": 0, "types": "", "no_extras": False, "kinds": "", "rates": ""}
    try:
        with open(os.path.join(SITES, name + " rules.json"), encoding="utf-8-sig") as fh:
            r.update({k: v for k, v in json.load(fh).items() if k in r})
        r["kbps"] = max(0, int(r["kbps"] or 0))
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return r


def broken_rules(r):
    """Plain messages for the site's rules this book breaks."""
    if not SITE["name"]:
        return []
    rules, out, name = SITE["rules"], [], SITE["name"]
    if r["kind"] == "Audiobook" and rules["kbps"] and r["kbps"] and r["kbps"] < rules["kbps"] * 0.95:      # a "64 kbps" file often measures 62 or 63
        out.append("%s wants at least %d kbps and this is %d." % (name, rules["kbps"], r["kbps"]))
    if rules["kinds"] and r["kind"] != "?" and r["kind"].lower() not in str(rules["kinds"]).lower():
        return ["%s doesn't take %ss." % (name, r["kind"].lower())]
    rates = [int(n) for n in re.findall(r"\d+", str(rules["rates"]))]
    if r["kind"] == "Audiobook" and rates and r["kbps"] and "FLAC" not in r.get("format", "") and not any(abs(r["kbps"] - n) <= n * 0.06 for n in rates):
        out.append("%s lists audiobooks as %s kbps, and this is %d. Look at its rules before you upload it." % (name, ", ".join(map(str, rates)), r["kbps"]))
    allowed = re.findall(r"[A-Z0-9]+", str(rules["types"]).upper())
    wrong = [f for f in r.get("format", "").split(", ") if f and f not in allowed] if allowed else []
    if wrong:
        out.append("%s doesn't take %s files. It takes: %s." % (name, " or ".join(wrong), ", ".join(allowed)))
    if rules["no_extras"] and r.get("extras"):
        out.append("%s doesn't want extra files. Please look at: %s." % (name, ", ".join(r["extras"][:4]) + (" and more" if len(r["extras"]) > 4 else "")))
    return out


def saved_key(name):
    """The person's own key from 'Sites/<name> key.txt' (the key itself, or the path of a file that holds it)."""
    try:
        with open(key_file(name), encoding="utf-8-sig") as fh:
            key = fh.read().strip()
        if os.path.isfile(key):
            with open(key, encoding="utf-8-sig") as fh:
                key = fh.read().strip()
        return key
    except (OSError, ValueError):
        return ""


class SimpleSite:
    """A site the person added with just its address. Many sites run on one of two common systems, so their searches work the same way."""
    WAYS = ("filter", "browse", "browse-plain")                # a site with the way "none" can't be searched, so the person does that

    def __init__(self, address, way, source=""):
        self.address, self.way, self.SOURCE = address, way, source
        self.NEEDS_KEY = way != "none"
        self.PAUSE = 2.5 if way == "filter" else 6
        self.NAMES_HAVE_AUTHOR = False                         # some leave the author out, so a same title must always be looked at

    @staticmethod
    def other_kind(book, kinds, name="", mixed=False):
        """"an e-book" or "an audiobook" when it's clearly not the kind we have, "" when it is or when it isn't clear, None when it's no book at all.
        mixed: the site may keep ebooks and audiobooks in one place, so only the format or the name can tell."""
        if re.search(r"(?i)^(movies?|tv|tv shows?|series|anime|games?|software|apps?|xxx)\b", kinds):
            return None
        audio = re.search(r"(?i)audio|m4b|m4a|\bmp3|\baac|flac", kinds) or re.search(r"(?i)audio ?book|m4b|\bmp3\b|\b(un)?abridged\b", name)
        ebook = re.search(r"(?i)epub|mobi|azw3|\bpdf|\bcb[rz]\b", kinds + " " + name)
        if not audio and not ebook and not mixed:
            ebook = re.search(r"(?i)e-?books?|manga|comic|magazine", kinds)
        if bool(audio) == bool(ebook):
            return ""
        return "" if bool(audio) == (book["kind"] == "Audiobook") else "an audiobook" if audio else "an e-book"

    def ask(self, key, get, **what):
        """One question to the site's API. If it says we're too fast, waits and tries once more."""
        for last in (False, True):
            try:
                if self.way == "filter":
                    return json.loads(get(self.address + "/api/torrents/filter", what, {"Authorization": "Bearer " + key, "Accept": "application/json"}))
                a = json.loads(get(self.address + "/ajax.php", what, {"Authorization": ("token " if self.way == "browse" else "") + key}))
                if a.get("status") == "success":
                    return a
                if last or "rate limit" not in str(a.get("error")).lower():
                    raise ValueError("the site said no")
            except urllib.error.HTTPError as ex:
                if last or ex.code != 429:
                    raise
            except OSError:                                     # no answer: one more try
                if last:
                    raise
            time.sleep(15)

    def search(self, book, key, get):
        if self.way == "filter":
            found = self.ask(key, get, name=book["search_text"], perPage=50)["data"]
            rows = [(x["attributes"], self.other_kind(book, "%s %s" % (x["attributes"].get("category") or "", x["attributes"].get("type") or ""), x["attributes"]["name"], True)) for x in found]
            return [{"name": a["name"], "link": a.get("details_link") or "%s/torrents" % self.address, "language": None, "other": other} for a, other in rows if other is not None]
        a = self.ask(key, get, action="browse", searchstr=book["search_text"])
        out = []
        for g in (a.get("response") or {}).get("results") or []:
            kinds = " ".join([str(g.get("category") or ""), str(g.get("releaseType") or "")] + [str(t.get("format") or "") for t in g.get("torrents") or []])
            other = self.other_kind(book, kinds)
            if other is not None:
                out.append({"name": html.unescape("%s - %s" % (g.get("artist") or "", g.get("groupName") or "")).strip(" -"), "link": "%s/torrents.php?id=%s" % (self.address, g.get("groupId")), "id": g.get("groupId"), "other": other})
        return out

    def details(self, found, key, get):
        """The author and narrator of one search result, asked from the site's API. Only needed where the search leaves the author out."""
        if self.way == "filter" or not found.get("id"):
            return {}
        a = self.ask(key, get, action="torrentgroup", id=found["id"])
        people = ((a.get("response") or {}).get("group") or {}).get("musicInfo") or {}
        who = lambda role: ", ".join(html.unescape(x["name"]) for x in people.get(role) or [] if x.get("name"))
        return {"author": who("artists"), "narrator": who("conductor")}


def check_name(name):
    """A site's name is also the name of its files, so it has to be a plain one that isn't taken."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,40}", name) or re.fullmatch(r"(?i)con|prn|aux|nul|(com|lpt)\d", name):
        raise ValueError("Give the site a short name with only letters, numbers and spaces.")
    if name.lower() in [n.lower() for n in site_names()]:
        raise ValueError("%s is already in your list, under Your sites." % name)
    if name.lower() in [n.lower() for n in ready_names()]:
        raise ValueError("%s is a ready-made site. Click Add next to it, and its rules are filled in for you." % name)


def add_own_site(q):
    """The person's own site. With a key it tries to find out how to search it; without one, or when they say so, it's saved as one they search themselves."""
    name, address, key = " ".join(str(q.get("name") or "").split()), str(q.get("address") or "").strip(), typed_key(q)
    check_name(name)
    parts = urllib.parse.urlsplit(address if "://" in address else "https://" + address)
    if parts.scheme not in ("https", "http") or not re.fullmatch(r"[A-Za-z0-9.-]+\.[A-Za-z]{2,}(:\d+)?", parts.netloc):
        raise ValueError("That doesn't look like a site address. Copy it from the top of your browser, like https://example.com")
    new = rules_from(q)
    if key and not q.get("plain"):
        try:
            add_site(address, key, name)
        except LookupError as ex:                              # reached it, but it can't be searched in a way I know
            return {"offer": str(ex)}
    else:
        os.makedirs(SITES, exist_ok=True)
        with open(os.path.join(SITES, name + ".site"), "w", encoding="utf-8") as fh:
            json.dump({"address": "%s://%s" % (parts.scheme, parts.netloc.lower()), "way": "none"}, fh, indent=1)
    save_rules(name, new)
    return {"name": name, "search": bool(key) and not q.get("plain")}


def rules_from(q):
    """The rules as the person filled them in, checked."""
    kbps = str(q.get("kbps") or "0").strip()
    if not kbps.isdigit() or int(kbps) > 512:
        raise ValueError("The lowest quality should be a number like 64, or 0 for any.")
    return {"text": str(q.get("text") or "").strip()[:50000], "kbps": int(kbps), "types": ", ".join(re.findall(r"[A-Z0-9]+", str(q.get("types") or "").upper())), "no_extras": bool(q.get("no_extras"))}


def save_rules(name, new):
    file = os.path.join(SITES, name + " rules.json")
    with open(file + ".new", "w", encoding="utf-8") as fh:
        json.dump(dict(site_rules(name), **new), fh, indent=1, ensure_ascii=False)
    os.replace(file + ".new", file)


def ready_names():
    try:
        return sorted((f[:-11] for f in os.listdir(READY) if f.endswith(" rules.json")), key=str.lower)
    except OSError:
        return []


def read_text(path):
    try:
        with open(path, encoding="utf-8-sig") as fh:
            return fh.read().strip()
    except (OSError, ValueError):
        return None


def ready_code(name):
    """The ready-made site's own file: a .py when it can upload or search in its own way, otherwise a .site."""
    return next((f for f in (name + ".py", name + ".site") if os.path.exists(os.path.join(READY, f))), None)


def ready_sites():
    """What the Sites page shows for each ready-made site."""
    out, mine = [], [n.lower() for n in site_names()]
    for name in ready_names():
        about, code = json.loads(read_text(os.path.join(READY, name + " rules.json")) or "{}").get("about") or {}, ready_code(name)
        if code:
            added = name.lower() in mine
            out.append({"name": name, "takes": about.get("takes", ""), "does": about.get("does", ""), "added": added, "newer": added and read_text(os.path.join(READY, code)) != read_text(os.path.join(SITES, code)),
                        "rules": added and read_text(os.path.join(READY, name + " rules.json")) != read_text(os.path.join(SITES, name + " rules.json"))})
    return out


def add_ready(name, what):
    """Copies a ready-made site, a newer version of it, or its rules into the person's own list. Their key and their own rules are only touched when they ask."""
    if name not in ready_names() or not ready_code(name):
        raise ValueError("I can't find that ready-made site.")
    os.makedirs(SITES, exist_ok=True)
    code, have = ready_code(name), name.lower() in [n.lower() for n in site_names()]
    if what != "add" and not have:
        raise ValueError("Add %s first." % name)
    files = {"add": [] if have else [code], "newer": [code], "rules": [name + " rules.json"]}[what]
    if what == "add" and not os.path.exists(os.path.join(SITES, name + " rules.json")):
        files.append(name + " rules.json")
    for f in files:
        to, new = os.path.join(SITES, f), read_text(os.path.join(READY, f))
        if os.path.exists(to):                                 # keep what was there
            os.replace(to, to + time.strftime(".bak-%Y-%m-%d %H%M%S"))
        with open(to + ".new", "w", encoding="utf-8", newline="\n") as fh:
            fh.write(new + "\n")
        os.replace(to + ".new", to)
    if SITE["name"] == name:
        use_site(name)
    return {"name": name}


def update_ready():
    """When the helper starts: the site files it came with replace older copies in the person's list. Keys and rules are never touched, and the old copy is kept."""
    done = []
    try:
        for r in ready_sites():
            if r["newer"]:
                add_ready(r["name"], "newer")
                done.append(r["name"])
    except Exception:                                          # never stop the helper from starting. The Sites page still has the button
        pass
    return done


def tracker_file(name):
    return os.path.join(SITES, name + " tracker.txt")


def add_site(address, key, name=""):
    """Works out how a new site answers searches, with a few small ones. Saves it only when a search works."""
    address = address.strip()
    parts = urllib.parse.urlsplit(address if "://" in address else "https://" + address)
    if parts.scheme != "https" or not re.fullmatch(r"[A-Za-z0-9.-]+\.[A-Za-z]{2,}(:\d+)?", parts.netloc):
        raise ValueError("That doesn't look like a site address. Copy it from the top of your browser, like https://example.com")
    if not key:
        raise ValueError("Paste your key in the box too.")
    address = "https://" + parts.netloc.lower()
    old, refused, blocked = SITE["pause"], False, False
    try:
        for way in SimpleSite.WAYS:
            site = SimpleSite(address, way)
            SITE["pause"] = max(old, site.PAUSE)
            try:
                site.search({"kind": "Audiobook", "search_text": "Lee Child"}, key, site_get)
            except urllib.error.HTTPError as ex:
                said = ex.read(3000).decode("utf-8", "replace").lstrip()
                if ex.code == 429:
                    raise ValueError("%s says there were too many searches. Wait a few minutes, then try again." % name)
                if ex.code in (400, 401, 403):
                    refused, blocked = refused or said.startswith("{"), blocked or not said.startswith("{")
                continue
            except OSError:
                raise ValueError("I couldn't reach %s. Check the address, or try again later." % address)
            except Exception:                                  # answered, but not this way
                continue
            with open(key_file(name) + ".new", "w", encoding="utf-8") as fh:
                fh.write(key)
            os.replace(key_file(name) + ".new", key_file(name))
            with open(os.path.join(SITES, name + ".site"), "w", encoding="utf-8") as fh:
                json.dump({"address": address, "way": way}, fh, indent=1)
            return name
    finally:
        SITE["pause"] = old
    if refused:
        raise ValueError("I found %s, but it said no to your key. Check you copied all of it, and that the key is allowed to search." % name)
    if blocked:
        raise LookupError("%s wouldn't let me search. It may not allow tools like this one, so ask its staff. You can still add it and search there yourself." % name)
    raise LookupError("I don't know how to search %s. You can still add it and search there yourself. If someone has made a site file for it, use that instead." % name)


def add_site_file(filename, text):
    """Puts a site file someone made in the Sites folder."""
    name, ext = os.path.splitext(os.path.basename(filename.replace("\\", "/")))
    if ext.lower() != ".py" or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,40}", name):
        raise ValueError("That isn't a site file. Its name should end in .py")
    if name.lower() in [n.lower() for n in site_names()]:
        raise ValueError("%s is already in your list." % name)
    try:
        compile(text, name, "exec")
    except (SyntaxError, ValueError):
        raise ValueError("That file has a mistake in it. Ask the person who made it.")
    if "def search(" not in text:
        raise ValueError("That isn't a site file for Book Upload Helper.")
    with open(os.path.join(SITES, name + ".py"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return name


def site_files(name):
    """Everything Book Upload Helper keeps for one site: (its own files, the torrents saved from it, the rest of the list of uploads)."""
    ends = [name + e for e in (" key.txt", " key.txt.new", " tracker.txt", " tracker.txt.new", " rules.json", " rules.json.new", ".site", ".py")]
    own = [os.path.join(SITES, f) for f in ends] + [os.path.join(SITES, f) for f in os.listdir(SITES) if any(f.startswith(e + ".bak") for e in ends)]
    cache = os.path.join(SITES, "__pycache__")
    if os.path.isdir(cache):
        own += [os.path.join(cache, f) for f in os.listdir(cache) if f.startswith(name + ".cpython")]
    sent = history()
    torrents = [os.path.join(FINISHED, safe("%s - %s" % (name, h["name"]), 180) + ".torrent") for h in sent if h["site"] == name]
    return [f for f in own if os.path.isfile(f)], [f for f in dict.fromkeys(torrents) if os.path.isfile(f)], sent, [h for h in sent if h["site"] != name]


def site_kinds():
    """For each site in the list: does it need a key, can it upload, and is a tracker address saved. Never the key or address itself."""
    out = {}
    for name in site_names():
        try:
            site = load_site(name)
            out[name] = {"key": site["needs_key"], "hand": by_hand(site["file"]), "upload": hasattr(site["file"], "upload") and not getattr(site["file"], "OWN_TRACKER", False), "tracker": os.path.isfile(tracker_file(name))}
        except ValueError:
            out[name] = {"key": True, "hand": False, "upload": False, "tracker": False}
    return out


def remove_site(name, sure):
    """First says what would go. With sure=True it deletes that, for good. Books and the torrent program are never touched."""
    if name not in site_names():
        raise ValueError("Pick a site first.")
    own, torrents, sent, rest = site_files(name)
    if not sure:
        goes = [name + " in your site list"]
        goes += ["Your API key for it, from this program's folder only"] if os.path.isfile(key_file(name)) else []
        goes += ["Your tracker address for it"] if os.path.isfile(tracker_file(name)) else []
        goes += ["The rules saved for it"] if os.path.isfile(os.path.join(SITES, name + " rules.json")) else []
        goes += ["Its site file. You need that file again if you come back"] if os.path.isfile(os.path.join(SITES, name + ".py")) and name not in ready_names() else []
        goes += ["%d torrent file%s saved from it" % (len(torrents), "" if len(torrents) == 1 else "s")] if torrents else []
        goes += ["The list of what you uploaded there (%d)" % (len(sent) - len(rest))] if len(sent) > len(rest) else []
        return {"goes": goes}
    left = []
    for f in own + torrents:
        try:
            os.remove(f)
        except OSError:
            left.append(f)
    if len(rest) != len(sent):
        with open(HISTORY + ".new", "w", encoding="utf-8") as fh:
            json.dump(rest, fh, indent=1, ensure_ascii=False)
        os.replace(HISTORY + ".new", HISTORY)
    forget_site(name)
    if settings()["site"] == name:
        save_settings({"site": ""})
    if SITE["name"] == name:
        use_site("")
        STATE["books"] = {}
    if left:
        raise ValueError("I couldn't delete %s. Close any program that has it open, then delete it yourself." % " or ".join(left))
    return {"text": name + " is removed."}


def load_site(name):
    if name not in site_names():
        raise ValueError("There is no file for %s in the Sites folder." % name)
    try:
        if os.path.exists(os.path.join(SITES, name + ".py")):
            spec = importlib.util.spec_from_file_location("site_file", os.path.join(SITES, name + ".py"))
            site = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(site)
        else:
            with open(os.path.join(SITES, name + ".site"), encoding="utf-8") as fh:
                saved = json.load(fh)
            site = SimpleSite(saved["address"], saved["way"], saved.get("source", ""))
        return {"name": name, "file": site, "search": site.search, "needs_key": bool(getattr(site, "NEEDS_KEY", True)), "pause": max(1, float(getattr(site, "PAUSE", 2))), "authors": bool(getattr(site, "NAMES_HAVE_AUTHOR", False))}
    except Exception:
        raise ValueError("The file for %s in the Sites folder has a mistake in it. Ask the person who made it." % name)


def use_site(name):
    if not name:
        return SITE.update(name="", search=None, key="", file=None)
    site = load_site(name)
    key = saved_key(name) if site["needs_key"] else ""
    if site["needs_key"] and not key:
        raise ValueError("I need your own %s key first. Click Sites, pick %s under Your sites and paste your key." % (name, name))
    SITE.update(name=name, search=site["search"], key=key, pause=site["pause"], authors=site["authors"], rules=site_rules(name), file=site["file"])


def typed_key(q):
    key = str(q.get("key") or "").strip()
    if re.search(r"\s", key) or len(key) > 4000 or not key.isprintable() or os.path.exists(key):
        raise ValueError("That doesn't look like a key. Copy only the key itself, with no spaces or other words.")
    return key


def test_site(name, key):
    """One small search with the key. Says in plain words how it went, and never shows the key."""
    site = load_site(name)
    if by_hand(site["file"]):
        return True, "I can't search %s, so there is nothing to test. You search there yourself." % name
    key = key or saved_key(name)
    if site["needs_key"] and not key:
        raise ValueError("Paste your key in the box first.")
    SITE["pause"] = max(SITE["pause"], site["pause"])
    try:
        if hasattr(site["file"], "test"):                      # a site file with its own way to test
            return site["file"].test(key, site_get)
        found = site["search"]({"kind": "Audiobook", "format": "M4B", "title": "The", "author": "Lee Child", "language": "English", "search_text": "Lee Child"}, key, site_get)
        if any(x["name"] for x in found or []):
            return True, "Working. %s answered and the key is fine." % name
        return False, "%s answered, but found no books in a test search. The key may be wrong, or the site has nothing to find. Check the key, then try again." % name
    except urllib.error.HTTPError as ex:
        if ex.code in (401, 403):
            return False, "%s said no to this key. Check you copied all of it, and that your account is allowed to use the API." % name
        if ex.code == 429:
            return False, "%s says there were too many searches. Wait a few minutes, then try again." % name
        return False, "%s had a problem (error %d). Try again later." % (name, ex.code)
    except OSError:
        return False, "%s didn't answer. Check your internet, or try again later." % name
    except Exception:
        return False, "%s answered, but not in a way I can read. The key may be wrong, or the site's file needs fixing." % name


class SameSite(urllib.request.HTTPRedirectHandler):
    """A key must only ever go to its own site, so don't follow a page that sends us somewhere else."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        a, b = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
        if (a.scheme, a.netloc) != (b.scheme, b.netloc):
            raise ValueError("sent to another address")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def by_hand(site):
    return getattr(site, "way", "") == "none"


def can_upload():
    return bool(SITE["name"] and hasattr(SITE["file"], "upload") and hasattr(SITE["file"], "name"))


def site_get(url, params=None, headers=None, raw=False, form=None):
    """Handed to the site file: fetches a page as text (or bytes with raw=True), never faster than that site's PAUSE. With form={...} the question is posted, for sites that want that."""
    time.sleep(max(0, SITE["pause"] - (time.time() - SITE["last"])))
    SITE["last"] = time.time()
    url += "?" + urllib.parse.urlencode(params, doseq=True) if params else ""
    with urllib.request.build_opener(SameSite).open(urllib.request.Request(url, data=urllib.parse.urlencode(form).encode() if form else None, headers=dict({"User-Agent": "BookHelper/1.0"}, **(headers or {}))), timeout=25) as a:
        data = a.read(20_000_000)
        return data if raw else data.decode("utf-8", "replace")


def site_post(url, data=None, files=None, headers=None, timeout=60, wait=True):
    """Sends a form, once. files is {"field": ("file name", bytes, "type")}. Gives back the answer as text."""
    if wait:
        time.sleep(max(0, SITE["pause"] - (time.time() - SITE["last"])))
        SITE["last"] = time.time()
    edge, body = "----book" + secrets.token_hex(16), b""
    for k, v in data.items() if isinstance(data, dict) else data or []:      # a list of pairs when a box is sent more than once
        body += ('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (edge, k, v)).encode("utf-8")
    for k, (name, content, kind) in (files or {}).items():
        body += ('--%s\r\nContent-Disposition: form-data; name="%s"; filename="%s"\r\nContent-Type: %s\r\n\r\n' % (edge, k, re.sub(r'["\r\n]', "", name), kind)).encode("utf-8") + content + b"\r\n"
    body += ("--%s--\r\n" % edge).encode()
    head = dict({"User-Agent": "BookHelper/1.0"}, **(headers or {}))
    head["Content-Type"] = "multipart/form-data; boundary=" + edge
    with urllib.request.build_opener(SameSite).open(urllib.request.Request(url, data=body, headers=head), timeout=timeout) as a:
        return a.read(5_000_000).decode("utf-8", "replace")


def words(t):
    return re.findall(r"[^\W_]+", re.sub(r"['\u2019]", "", html.unescape(t or "")).lower())


def search_texts(t):
    """The title as plain words, and once more with the ' in it: some sites only find Devil's Gate that way, others only as devils gate."""
    plain_one = " ".join(words(t))
    signed = " ".join(re.sub(r"[^\w']+", " ", html.unescape(t or "").replace("\u2019", "'").lower()).split())
    return [plain_one] + ([signed] if re.search(r"\w'\w", signed) else [])


def search_title(r, d):
    """Everything the site finds for this title, each page once."""
    out, seen = [], set()
    for text in search_texts(d["title"]):
        for x in SITE["search"](dict(d, kind=r["kind"], format=r.get("format", ""), search_text=text), SITE["key"], site_get) or []:
            if x.get("link") not in seen:
                seen.add(x.get("link"))
                out.append(x)
    return out


def bare_title(t):
    """The title without brackets or an ending like ": A Novel", because sites often leave those out."""
    t = re.sub(r"\(.*?\)|\[.*?\]", " ", t or "").strip()
    short = re.sub(r"(?i)(\s*[:,\u2013-]\s*an?\s+([\w' ]+\s)?(novel|novella|thriller|mystery|memoir|short story)( of .*)?|\s+a novel)$", "", t).strip()
    return short if words(short) else t


def without_series(t, series):
    """Enigma: An FBI Thriller, Book 21 is just Enigma when the series is An FBI Thriller. Star Wars: Thrawn stays whole, because Star Wars alone says too little."""
    m = re.match(r"(.+?)(?:\s*:\s+|\s+[\u2013\u2014-]\s+|\s*[\(\[])(.+?)[\)\]]?$", (t or "").strip())
    if not m:
        return t
    said = lambda x: [w for w in words(x) if w not in SMALL]
    end, known = said(re.sub(r"(?i)[\s,:#-]*\b(book|volume|vol|no)?\b[\s.#]*\d+(\.\d+)?\s*$", "", m[2])), said(series)
    head = said(m[1])
    return m[1].strip() if head and end and all(w in known or w in ("series", "novel", "book") for w in end) and any(w in known for w in end) and not all(w in known for w in head) else t


BRAND = re.compile(r"(?i)^(tom clancy|robert ludlum|clive cussler|vince flynn|robert b\.? parker|w\.? ?e\.? ?b\.? griffin)(['\u2019]s)?\s*(\(tm\)|\u2122)?\s*[:\u2013-]?\s+(?=\w)")


def without_brand(t):
    """Tom Clancy Chain of Command is by Marc Cameron. Some sites leave the famous name out of the title, so only the rest is looked for."""
    return BRAND.sub("", t or "")


def same_line(name, d):
    """Is the book's series in this name too? Same title and same series is the same book, whichever author the site shows (Tom Clancy or Mark Greaney)."""
    w, title = set(words(name)), set(words(d.get("title", "")))
    for s in (d.get("series") or "").split(","):
        said = [x for x in words(re.sub(r"\(.*?\)|#.*", " ", s)) if x not in SMALL and x not in ("novel", "novels", "series", "book", "books", "universe")]
        if len(said) > 1 and all(x in w for x in said) and any(x not in title for x in said):
            return True
    return False


def in_order(name, title):
    """Are the title's words in the name in the same order? Kill Alex Cross isn't Cross Kill. The parts around a colon or comma may swap: Star Wars: Thrawn, Thrawn (Star Wars)."""
    w = words(name)
    for part in re.split(r"[:;,/\u2013\u2014]|\s-\s", bare_title(title)):
        rest = iter(w)
        if not all(k in rest for k in words(part) if k not in SMALL):
            return False
    return True


def only_the_series(name, title, names):
    """For a book named after its own series (Orphan X): is this another book of the series? Then the title isn't at the start or right after the author."""
    w = [x for x in words(name) if x not in SMALL]
    return not any(w[i:i + len(title)] == title for i in [0] + [k + 1 for k, x in enumerate(w) if x in names])


def with_author(x, hit, ask):
    """Adds "by ... read by ..." to a search result whose name has no author. Returns the author, or "" when the site doesn't say."""
    d = {"author": x.get("author"), "narrator": x.get("narrator")}
    if not d["author"] and ask and hasattr(SITE["file"], "details"):
        try:
            d = SITE["file"].details(x, SITE["key"], site_get) or {}
        except Exception:                                      # not knowing the author is fine, the person is asked to look
            d = {}
    author = str(d.get("author") or "").strip()
    if author:
        hit["name"] += " by " + author + (", read by " + str(d["narrator"]) if d.get("narrator") else "")
    return author


OWN = {"site": None, "books": {}, "files": {}}                 # what is seeding on the picked site, by the sizes of the sound files


def sizes_of(rows):
    """The sizes of the sound files, or of the ebooks when there is no sound. Two different books never have the same ones to the byte."""
    return tuple(sorted(n for name, n in rows if name.lower().endswith(AUDIO)) or sorted(n for name, n in rows if name.lower().endswith(EBOOK)))


def look_at_own():
    """Asks qBittorrent what it has with the tag "<site> Upload". Without qBittorrent this does nothing."""
    site, q = SITE["name"], settings()["qbit"].rstrip("/") + "/api/v2/torrents/"
    OWN.update(site=None, books={})
    if not site:
        return
    def files(t):
        if t["hash"] not in OWN["files"]:
            with urllib.request.urlopen(q + "files?hash=" + t["hash"], timeout=10) as a:
                OWN["files"][t["hash"]] = sizes_of([(f["name"], f["size"]) for f in json.loads(a.read())])
        return OWN["files"][t["hash"]], t["name"]
    try:
        with urllib.request.urlopen(q + "info?" + urllib.parse.urlencode({"tag": site + " Upload"}), timeout=10) as a:
            mine = [t for t in json.loads(a.read()) if t["progress"] == 1]
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            books = dict(pool.map(files, mine))
        books.pop((), None)
        OWN.update(site=site, books=books)
    except Exception:                                          # no qBittorrent here, or another program: the site's own search still works
        pass


def own(r):
    """The name of the person's own torrent of this book on the picked site, or ''."""
    if not SITE["name"] or OWN["site"] != SITE["name"] or not OWN["books"]:
        return ""
    return OWN["books"].get(sizes_of([(f, os.path.getsize(f)) for f in files_of(r["path"])]), "")


def check_site(r):
    """Sets r['site'] to what the site said. A failed search is never the same as 'not there'."""
    r["site"] = None
    d, there, similar, others, seen, also, looked = r["details"], [], [], [], set(), [], set()
    if not SITE["name"] or r["hard"] or r.get("unfinished"):
        return
    have = own(r)
    if have:
        r["site"], r["ok"] = {"name": SITE["name"], "state": "there", "hits": [{"name": have, "link": ""}], "own": True}, False
        return judge(r)
    if SITE["rules"]["kinds"] and r["kind"].lower() not in SITE["rules"]["kinds"].lower():
        return judge(r)                                        # the site doesn't take these at all, so there is nothing to look for
    if by_hand(SITE["file"]):
        r["site"] = {"name": SITE["name"], "state": "byhand", "hits": [], "link": SITE["file"].address}
        return judge(r)
    names = [words(a)[-1] for a in re.split(r"[,;&]", d.get("author", "")) if words(a)]
    titles = [d.get("title", "")] + ([r["name_title"]] if r["pick"] is None and r.get("name_title") else [])      # not sure which book it is: try the folder's title too
    titles = [without_brand(without_series(t, d.get("series", ""))) for t in titles]
    titles = {" ".join(words(bare_title(t))): t for t in reversed(titles)}
    titles = dict(reversed(titles.items()))
    if not next(iter(titles)) or not names:
        r["site"] = {"name": SITE["name"], "state": "skipped", "hits": []}
        return judge(r)
    english = d.get("language", "English").lower()[:2] == "en"
    try:
        for title, full in ((t, f) for t, f in titles.items() if t):
            main = [w for w in title.split() if w not in SMALL] or title.split()
            in_series = all(k in words(d.get("series", "")) for k in main)
            for text in [title + " " + names[0], title] + search_texts(bare_title(full))[1:]:                             # with the author's last name, then the title alone
                found = SITE["search"](dict(d, kind=r["kind"], format=r.get("format", ""), search_text=text), SITE["key"], site_get) or []
                for x in sorted(found, key=lambda x: bool(x.get("other"))):             # "other": the site has it as an e-book and ours is an audiobook, or the other way round
                    w = set(words(x["name"]))
                    hit = {"name": str(x["name"]), "link": str(x.get("link") or "") if str(x.get("link") or "").startswith("https://") else ""}
                    if not all(k in w for k in main) or not in_order(x["name"], full) or (english and (OTHER_LANGUAGE.search(x["name"]) or str(x.get("language") or "en").lower()[:2] != "en")):
                        continue
                    if in_series and any(n in w for n in names) and only_the_series(x["name"], main, names):
                        continue
                    only_title = [k for k in words(x["name"]) if k not in SMALL and not NOT_TITLE.fullmatch(k)] == main                  # a one-word title like Hero!, with no author shown
                    same = there if any(n in w for n in names) or same_line(x["name"], d) else similar if only_title or (len(main) > 1 and len(w) <= len(main) + 9) else None      # a much longer name is another book
                    if x.get("other"):                              # never a reason to stop, but the person must know about it
                        if same is not None and hit["link"] not in looked:
                            looked.add(hit["link"])
                            author = "" if same is there else with_author(x, hit, len(looked) <= 3)
                            if not author or any(n in words(author) for n in names):
                                also.append(dict(hit, what=str(x["other"])))
                        continue
                    if same is similar:
                        if hit["link"] and hit["link"] in seen:                             # the second search finds the same ones again
                            continue
                        seen.add(hit["link"])
                        author = with_author(x, hit, len(seen) <= 4)
                        if author and any(n in words(author) for n in names):
                            if in_series and only_the_series(x["name"], main, names):
                                continue
                            same = there
                        elif author:
                            same = others
                    if same is not None and hit not in same:
                        if x.get("narrator") and "read by" not in hit["name"]:
                            hit["name"] += ", read by " + str(x["narrator"])
                        if hit not in same:
                            same.append(hit)
                if there:
                    break
        r["site"] = {"name": SITE["name"], "state": "there" if there else "similar" if similar or others else "none", "hits": (there or similar or others)[:5], "other_author": bool(not there and (SITE["authors"] or not similar)), "also": also[:3]}
        r["asked"], r["look"] = time.time(), LOOK
    except Exception:                                          # any trouble in a site file means "not checked", never "not there"
        r["site"] = {"name": SITE["name"], "state": "failed", "hits": []}
    judge(r)


PASTED = []                                                    # what the person copied from a site's search page, as [(words, text)]


def pasted():
    return PASTED if STATE["pasted"] is None else STATE["pasted"]


def add_pasted(text):
    for part in re.split(r"[\r\n\t]+", text):
        w = words(part)
        if w and len(PASTED) < 60000:
            PASTED.append((w, part.strip()[:200]))


def pasted_hits(r):
    """Lines the person pasted that look like this book: its whole title, with the author on that line or right beside it."""
    d = r.get("details") or {}
    names = {words(a)[-1] for a in re.split(r"[,;&]", d.get("author", "")) if words(a)}
    title = words(bare_title(d.get("title")))
    main = [w for w in title if w not in SMALL] or title
    if not main or not names or r.get("hard"):
        return []
    in_series, hits = all(k in words(d.get("series", "")) for k in main), []
    for i, (w, text) in enumerate(pasted()):
        if not all(k in w for k in main) or not in_order(text, d.get("title")):
            continue
        near = names & {x for other, _ in pasted()[max(0, i - 2):i + 3] for x in other}
        if in_series and names & set(w) and only_the_series(text, main, names):
            continue
        if (near or (len(main) > 1 and len(w) <= len(main) + 9)) and text not in hits:
            hits.append(text)
    return hits[:5]


def searched_for(r):
    """Did the person paste a search that shows this book's author? Then a book that isn't in it can be called looked for."""
    names = [" ".join(words(a)) for a in re.split(r"[,;&]", (r.get("details") or {}).get("author", "")) if len(words(a)) > 1]
    return any(" %s " % n in " %s " % " ".join(w) or " %s " % " ".join(n.split()[-1:] + n.split()[:-1]) in " %s " % " ".join(w) for w, _ in pasted() for n in names)


def compare_pasted(text):
    """Compares every book with what was pasted. Being absent proves nothing, so it never says a book isn't on the site."""
    if not words(text):
        raise ValueError("The box is empty. Copy the results page first, then paste it in the box.")
    add_pasted(text)
    found = 0
    for r in STATE["books"].values():
        old, new = r.get("pasted") or [], pasted_hits(r) or r.get("pasted_before") or []
        found += bool(new)
        if new != old and not r.get("uploaded"):
            r["pasted"], r["ok"], r["preview"] = new, False, None
            judge(r)
        elif (r.get("site") or {}).get("state") == "byhand":
            judge(r)
    n = len(STATE["books"])
    if SITE["name"] and by_hand(SITE["file"]):
        rest = [r for r in STATE["books"].values() if (r.get("site") or {}).get("state") == "byhand" and not r.get("pasted")]
        seen = sum(r["site"]["looked"] for r in rest)
        out = ["%d of your %d books look like they're in there, so they're under Please check." % (found, n) if found else "None of your books are in there."]
        out += ["%d other book%s by authors you searched for %s there." % (seen, "" if seen == 1 else "s", "isn't" if seen == 1 else "aren't")] if seen else []
        out += ["%d still need a search for their author." % (len(rest) - seen)] if len(rest) > seen else []
        return " ".join(out + ["If the site had more than one page of results, paste the others too."])
    if not found:
        return "None of your %d books are in what you pasted. That only counts for the books you searched for." % n
    return "%d of your %d books look like they're in what you pasted. %s marked Please check. For the others it means nothing unless you searched for them too." % (found, n, "It's" if found == 1 else "They're")


def length_ok(r, c):
    return abs(r["minutes"] - c["minutes"]) <= max(1.5, c["minutes"] * 0.02)


def choose(r, n):
    r["pick"], r["ok"], r["site"], r["preview"] = n, False, None, None
    c = r["choices"][n] if n is not None else {}
    d = {k: c.get(k) or r.get("inside", {}).get(k, "") for k in FIELDS}
    d["title"], d["author"] = d["title"] or r["title"], d["author"] or r["author"]
    d["narrator"] = d["narrator"] or r.get("file_narrator", "")
    d["abridged"], d["genres"], d["asin"] = bool(c.get("abridged")), c.get("genres") or [], c.get("asin") or ""
    r["details"] = d
    judge(r)


NOT_PERSON = re.compile(r"(?i)\d|audio|studio|publish|record|media|books?\b|unknown|various|cast\b|\.com|www")
ACTED = re.compile(r"(?i)dramati[sz]ed|full[- ]cast|graphic ?audio|radio (drama|play)|bbc radio")


def voices_in(text):
    """The people named in a narrator field. Anything that doesn't look like a person's name is left out."""
    text = re.sub(r"(?i)^\s*(read|narrated|performed)( by|:)\s*", "", text or "")
    return [v.strip() for v in re.split(r"\s*[,;&/]\s*|\s+and\s+", text) if len(v.split()) >= 2 and not NOT_PERSON.search(v)]


def file_voices(r):
    """Who the person's own copy says is reading it."""
    said = voices_in(r.get("file_narrator"))
    for text in (r.get("file_title", ""), r.get("name", "")):
        m = re.search(r"(?i)\b(?:read|narrated|performed) by ([^()\[\]{}]+)", text)
        said += voices_in(m[1]) if m and not said else []
    return [v for v in said if not same_person(r["details"].get("author", ""), [v])]


def file_number(r, series):
    """The book's number in its series, as the person's own files give it. '' when they don't."""
    names = [norm(re.sub(r"#\S+$", "", x)) for x in series.split(", ")]
    for text in (r.get("file_title", ""), r.get("name", "")):
        t = norm(re.sub(r"[\[\]{}()]", " ", text))              # norm turns 24.4 into 24 4
        for n in filter(None, names):
            m = re.search(r"\b%s (?:book )?0*(\d{1,3}(?: \d)?)\b" % re.escape(n), t) or re.match(r"0*(\d{1,3}(?: \d)?) %s\b" % re.escape(n), t)
            if m:
                return m[1].replace(" ", ".")
        m = re.search(r"(?i)\bbook\s*#?0*(\d{1,3}(?:\.\d+)?)\b", text)
        if m:
            return m[1]
    return ""


def version_warnings(r, c):
    """Things that look right but aren't: another recording, another version, another number."""
    out, d = [], r["details"]
    mine, theirs = "%s %s" % (r.get("file_title", ""), r.get("name", "")), "%s %s %s %s" % (c["title"], c["subtitle"], c.get("narrator", ""), c.get("publisher", ""))
    voices, found = file_voices(r), voices_in(d.get("narrator"))
    if voices and found and not any(same_person(v, found) or same_person(f, [v]) for v in voices for f in found):
        out.append("Your file says it's read by %s, but the book I found is read by %s. It may be another recording. Play the first minute to hear who it is." % (", ".join(voices), ", ".join(found)))
    if re.search(r"(?i)(?<!un)\babridged\b", mine) and not c.get("abridged"):
        out.append("Your file says it's the shortened version (abridged), but the book I found is the full one.")
    elif c.get("abridged"):
        out.append("The book I found is the shortened version (abridged). Make sure yours is too, and that the site takes those.")
    if bool(ACTED.search(mine)) != bool(ACTED.search(theirs)):
        out.append("Your file says it's acted by a full cast, but the book I found isn't." if ACTED.search(mine) else "The book I found is acted by a full cast. Make sure yours is too, and not one person reading it.")
    numbers, number = re.findall(r"#0*(\d+(?:\.\d+)?)", d.get("series", "")), file_number(r, d.get("series", ""))
    also = re.findall(r"(?i)\bbook\s*#?0*(\d{1,3}(?:\.\d+)?)\b", c["subtitle"])      # a book can be in two series: Harry Bosch, Book 16 (Mickey Haller, Book 3)
    if numbers and also and not set(also) & set(numbers):            # Audible sometimes says two different things about one book
        out.append("The book I found says both book %s and book %s in the series. Look on the author's own website, then put the right number in under Change the details." % (" and ".join(also), " and ".join(numbers)))
    elif numbers and number and number not in numbers:
        out.append("Your file says this is book %s in the series, but I found %s. Look on the author's own website, then put the right number in under Change the details." % (number, " and ".join(numbers)))
    return out


def site_refuses(r):
    """Why the picked site won't take this book, in its site file's own words. '' when it will, or when the site file doesn't say."""
    if not can_upload() or not hasattr(SITE["file"], "refuses") or not (r["details"].get("title") and r["details"].get("author")):
        return ""
    try:
        return str(SITE["file"].refuses(for_site(r)) or "")
    except Exception:                                          # a mistake in a site file must not stop the check. Uploading asks again
        return ""


def my_upload(r):
    """Is the one on the site the person's own upload? Then there is nothing left to check."""
    s = r.get("site") or {}
    if s.get("own"):
        return True
    try:
        return s.get("state") == "there" and bool({x["link"] for x in s["hits"] if x["link"]} & {h.get("link") for h in history() if h["site"] == SITE["name"]})
    except ValueError:
        return False


def judge(r):
    """Turns what we know into plain messages. No messages means ready."""
    p, c = list(r["hard"]) + list(r["file"]), r["choices"][r["pick"]] if r["pick"] is not None else None
    if r.get("unfinished"):
        r["problems"], r["status"] = ["Still downloading or copying. That's fine, look again when it has finished."], "wait"
        return
    where = "Audible" if r["kind"] == "Audiobook" else "Apple Books, Google Books or Open Library"
    if not r["hard"]:
        if not r["author"] and not c:
            p.append("I can't tell the author from the title in this name. Type them in below and search again, or rename it like: Author - Title.")
        elif r["down"] and not c:
            p.append("%s didn't answer, so this book hasn't been looked up yet. Try searching again in a few minutes." % where)
        elif not c and r["choices"]:
            n = len(r["choices"])
            p.append("I found %d that could match. Which one is it?" % n if n > 1 else "I found one that might be it. Is it the right book?")
        elif not c:
            p.append("I can't find this book on %s. Check the author and title below, or fill the details in yourself." % where)
        if c and r["minutes"] and c.get("minutes") and not length_ok(r, c):
            short = r["minutes"] < c["minutes"]
            p.append("Your copy is %s but the real book is %s. %s" % (hm(r["minutes"]), hm(c["minutes"]), "Part of it may be missing." if short else "It may be another edition, or have extras in it."))
        if c and r["kind"] == "Audiobook":
            p += version_warnings(r, c)
        voices = [r.get("file_narrator", ""), c.get("narrator", "") if c else ""]
        if (c and c.get("ai")) or any(AI_VOICE.search(v) for v in voices):
            p.append("This book is read by a computer voice, not a person. Many places don't take those.")
        if not r["pic"] and not r["details"].get("cover"):
            p.append("There is no cover picture for this book.")
        if SITE["name"] and c and not r["details"].get("description"):
            p.append("There is no description for this book. Write a short one under Change the details.")
        r["refused"] = site_refuses(r)
        p += [r["refused"]] if r["refused"] else []
        p += broken_rules(r)
        r["pasted"] = pasted_hits(r) or r.get("pasted_before") or []
        if r["pasted"]:
            p.append("This looks like it's in the results you pasted. Make sure it's the same book.")
        s = r.get("site")
        if s and s["state"] == "byhand":
            now = searched_for(r)
            s["looked"] = now or bool(s.get("looked_before"))
            if now:
                r["asked"], r["look"] = time.time(), LOOK
            if not s["looked"] and not r["pasted"] and not r["ok"]:
                p.append("This isn't checked on %s yet, because I can't search there." % s["name"])
        if s and s["state"] not in ("none", "byhand") and not (s["state"] == "similar" and s.get("other_author")):      # same title by somebody else is only worth a mention
            p.append({"there": "This looks like it is already on %s. Click to make sure it is the same book, not another one in the series:", "similar": "%s has the same title, but I can't see the author. Look at it before you decide:",
                      "failed": "%s didn't answer, so I don't know if this book is already there. Check by hand.",
                      "skipped": "I couldn't check %s, because I don't know the title and author yet."}[s["state"]] % s["name"])
    r["mine"] = not r["hard"] and my_upload(r)
    if r["mine"]:
        p = [("You're already seeding this on %s:" if r["site"].get("own") else "You already uploaded this to %s:") % SITE["name"]]
    r["problems"] = p
    r["status"] = "bad" if r["hard"] else "ready" if not p or r["ok"] else "check"


def read_book(path, floor):
    name = os.path.basename(path.rstrip("\\/"))
    r = {"path": path, "name": os.path.splitext(name)[0] if os.path.isfile(path) else name, "kind": "Audiobook", "title": "", "author": "", "minutes": 0, "kbps": 0,
         "find": FIND, "pic": False, "hard": [], "file": [], "choices": [], "pick": None, "ok": False, "down": False, "made": "", "note": "", "details": {}}
    files = files_of(path)
    low = [f.lower() for f in files]
    au, eb = [f for f in files if f.lower().endswith(AUDIO)], [f for f in files if f.lower().endswith(EBOOK)]
    r["kind"], r["size"] = "Audiobook" if au or not eb else "Ebook", sum(os.path.getsize(f) for f in files)
    r["format"] = ", ".join(sorted({os.path.splitext(f)[1][1:].upper() for f in au or eb}))
    r["pic"] = any(f.endswith(PIC) for f in low)
    r["unfinished"] = any(f.endswith(UNFINISHED) for f in low)
    r["extras"] = [os.path.basename(f) for f in files if not f.lower().endswith(AUDIO + EBOOK + PIC + (".nfo", ".cue", ".opf"))]
    if r["unfinished"]:
        pass
    elif not au and not eb:
        r["hard"].append("There is no audiobook or ebook in this folder.")
    elif any(os.path.getsize(f) == 0 for f in au + eb):
        r["hard"].append("One of the files is empty.")
    elif au:
        pic = r["pic"]
        read_audio(au, r, floor)
        r["pic"] = r["pic"] or pic
        if eb:
            r["file"].append("There is an audiobook and an ebook mixed in this folder. Please look at it by hand.")
    else:
        pic = r["pic"]
        read_ebook(eb, r)
        r["pic"] = r["pic"] or pic
    if r["hard"] or r["unfinished"]:
        choose(r, None)
    else:
        look_up(r)
        check_site(r)
    return r


# ------------------------------------------------------------------ making the files
def bencode(x):
    if isinstance(x, int):
        return b"i%de" % x
    if isinstance(x, str):
        x = x.encode("utf-8")
    if isinstance(x, bytes):
        return b"%d:%s" % (len(x), x)
    if isinstance(x, list):
        return b"l" + b"".join(map(bencode, x)) + b"e"
    return b"d" + b"".join(bencode(k) + bencode(x[k]) for k in sorted(x, key=lambda k: k if isinstance(k, bytes) else k.encode())) + b"e"


def make_torrent(book, tracker, source):
    """A private v1 torrent with the audio, ebook and picture files only."""
    one = os.path.isfile(book)
    files = [f for f in files_of(book) if one or f.lower().endswith(AUDIO + EBOOK + PIC)]
    total = sum(os.path.getsize(f) for f in files)
    piece = 32768
    while total / piece > 1500 and piece < 16777216:
        piece *= 2
    pieces, buf = [], b""
    for f in files:
        with open(f, "rb") as fh:
            while True:
                part = fh.read(piece - len(buf))
                if not part:
                    break
                buf += part
                if len(buf) == piece:
                    pieces.append(hashlib.sha1(buf).digest())
                    buf = b""
    if buf:
        pieces.append(hashlib.sha1(buf).digest())
    info = {"name": os.path.basename(book.rstrip("\\/")), "piece length": piece, "pieces": b"".join(pieces), "private": 1}
    if source:
        info["source"] = source
    if one:
        info["length"] = total
    else:
        info["files"] = [{"length": os.path.getsize(f), "path": os.path.relpath(f, book).split(os.sep)} for f in files]
    return bencode({"announce": tracker, "created by": "Book Upload Helper", "creation date": int(time.time()), "info": info})


LANGUAGES = {"en": "English", "de": "German", "fr": "French", "es": "Spanish", "it": "Italian", "nl": "Dutch", "da": "Danish", "sv": "Swedish", "no": "Norwegian", "fi": "Finnish", "pl": "Polish", "pt": "Portuguese"}


def describe(r, template):
    """Fills in the template. A line whose {words} are all empty is left out."""
    d = dict(r["details"], length=hm(r["minutes"]) if r["minutes"] else "", bitrate="%d kbps" % r["kbps"] if r["kbps"] else "", format=r.get("format", ""), type=r["kind"], size="%.0f MB" % (r["size"] / 1048576))
    d["language"] = LANGUAGES.get(str(d.get("language") or "").lower().split("-")[0], d.get("language") or "")      # ebooks only say en
    out = []
    for line in template.splitlines():
        keys = [k for k in re.findall(r"\{(\w+)\}", line) if k in d]
        if keys and not any(d[k] for k in keys):
            continue
        out.append(re.sub(r"\{(\w+)\}", lambda m: str(d[m[1]]) if m[1] in d else m[0], line).rstrip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip() + "\n"


def make(r, s, template):
    base = os.path.join(FINISHED, safe("%s - %s" % (r["details"]["author"] or "Unknown", r["details"]["title"])))
    out, n = base, 2
    while os.path.exists(out):
        out, n = "%s (%d)" % (base, n), n + 1
    os.makedirs(out)
    notes = []
    with open(os.path.join(out, "Description.txt"), "w", encoding="utf-8") as fh:
        fh.write(describe(r, template))
    extra = {"length_minutes": round(r["minutes"]), "bitrate_kbps": r["kbps"], "format": r.get("format", ""), "type": r["kind"], "size_bytes": r["size"], "folder": r["path"]}
    with open(os.path.join(out, "Details.json"), "w", encoding="utf-8") as fh:      # for other tools to read
        json.dump(dict(r["details"], **extra), fh, indent=1, ensure_ascii=False)
    try:
        if r["details"].get("cover", "").startswith("https://"):
            data = fetch(r["details"]["cover"])
            if data[:3] != b"\xff\xd8\xff" and data[:4] != b"\x89PNG":
                raise ValueError
            with open(os.path.join(out, "Cover" + (".png" if data[:1] == b"\x89" else ".jpg")), "wb") as fh:
                fh.write(data)
    except (OSError, ValueError):
        notes.append("I couldn't download the cover.")
    if s["tracker"]:
        data = make_torrent(r["path"], s["tracker"], s["source"])
        with open(os.path.join(out, safe(os.path.basename(out)) + ".torrent"), "wb") as fh:
            fh.write(data)
    else:
        notes.append("No torrent was made, because there is no tracker address %s." % s.get("place", "in Settings yet"))
    r["made"], r["note"] = out, " ".join(notes)


# ------------------------------------------------------------------ uploading: one book at a time, only when the person presses the button
@one_at_a_time
def history():
    try:
        with open(HISTORY, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return []
    except ValueError:                                         # never guess what was sent before
        raise ValueError("I can't read my list of uploads (Uploaded.json), so I won't send anything. Please get help with that file.")


@one_at_a_time
def remember(entry):
    """Writes one upload to the list, replacing the same book on the same site."""
    old = [h for h in history() if (h["site"], h["book"]) != (entry["site"], entry["book"])]
    with open(HISTORY + ".new", "w", encoding="utf-8") as fh:
        json.dump(old + [entry], fh, indent=1, ensure_ascii=False)
    os.replace(HISTORY + ".new", HISTORY)


def bdecode(b, i=0):
    """Reads a .torrent. Returns the value and where it ends."""
    c = b[i:i + 1]
    if c == b"i":
        e = b.index(b"e", i)
        return int(b[i + 1:e]), e + 1
    if c in (b"l", b"d"):
        out, i = [], i + 1
        while b[i:i + 1] != b"e":
            v, i = bdecode(b, i)
            out.append(v)
        return (out if c == b"l" else dict(zip(out[::2], out[1::2]))), i + 1
    e = b.index(b":", i)
    n = int(b[i:e])
    return b[e + 1:e + 1 + n], e + 1 + n


def torrent_info(data):
    try:
        return bdecode(data)[0][b"info"]
    except (ValueError, KeyError, TypeError, IndexError, RecursionError):
        raise ValueError("That isn't a torrent file.")


def same_files(a, b):
    return all(a.get(k) == b.get(k) for k in (b"name", b"length", b"files", b"piece length", b"pieces"))


def picture_size(b):
    """Width and height of a JPG or PNG. (0, 0) when it can't tell."""
    if b[:4] == b"\x89PNG":
        return int.from_bytes(b[16:20], "big"), int.from_bytes(b[20:24], "big")
    i = 2
    while i + 9 < len(b) and b[i] == 0xFF:
        if 0xC0 <= b[i + 1] <= 0xCF and b[i + 1] not in (0xC4, 0xC8, 0xCC):
            return int.from_bytes(b[i + 7:i + 9], "big"), int.from_bytes(b[i + 5:i + 7], "big")
        i += 1 if b[i + 1] == 0xFF else 2 + int.from_bytes(b[i + 2:i + 4], "big")
    return 0, 0


def cover_of(r):
    """The cover as JPG or PNG bytes: the online one, else a picture in the book's folder."""
    pics = []
    if r["details"].get("cover", "").startswith("https://"):
        try:
            pics.append(fetch(r["details"]["cover"]))
        except (OSError, ValueError):
            pass
    for f in files_of(r["path"]):
        if f.lower().endswith(PIC):
            with open(f, "rb") as fh:
                pics.append(fh.read())
        elif f.lower().endswith(".epub"):
            pics.append(epub_cover(f))
    good_ones = [p for p in pics if len(p) >= 5000 and (p[:3] == b"\xff\xd8\xff" or p[:4] == b"\x89PNG")]
    if not good_ones:
        raise ValueError("I couldn't get a good cover picture for this book. Put one called cover.jpg in the book's folder, then check your books again.")
    return max(good_ones, key=lambda p: min(picture_size(p)))


def mediainfo_of(path):
    try:
        if importlib.util.find_spec("pymediainfo") is None:
            get_part("pymediainfo")
        from pymediainfo import MediaInfo
    except ImportError:
        if sys.platform == "linux":
            raise ValueError("I couldn't get the small part that is needed for uploading. Check that you're online, then try again. Nothing was uploaded.")
        raise ValueError("One small part is missing for uploading. Close Book Upload Helper, open the Start menu, type cmd, press Enter, then type this and press Enter:  py -m pip install pymediainfo")
    text = str(MediaInfo.parse(path, output="", full=False)).replace(os.path.dirname(path) + os.sep, "")
    if re.search(r"[A-Za-z]:\\|/home/|/Users/", text):
        raise ValueError("The technical details of this book show a folder name from your computer, so I stopped.")
    return "\n".join(text.splitlines())


def for_site(r, **more):
    """What the site's file gets to know about a book."""
    return dict(r["details"], kind=r["kind"], format=r.get("format", ""), kbps=r["kbps"], minutes=round(r["minutes"]), already=(r.get("site") or {}).get("state") == "there", **more)


class Sender:
    """Handed to the site file's upload(). get and post are for the small things (like a picture). send is the real upload and works once."""
    def __init__(self, entry, torrent, cover, mediainfo):
        self.entry, self.torrent, self.cover, self.mediainfo, self.sent = entry, torrent, cover, mediainfo, False
        self.said = ""                                         # what the site answered to the upload, to show when it can't be understood
        self.get, self.post = site_get, site_post

    def send(self, url, data=None, files=None, headers=None):
        if self.sent:
            raise ValueError("The site's file tried to send this book twice, so I stopped.")
        self.sent = True
        self.entry.update(state="no answer")                   # written down first: if the answer never comes, it must not be sent again
        remember(self.entry)
        try:
            self.said = site_post(url, data, files, headers, 180)
            return self.said
        except urllib.error.HTTPError as ex:
            if 400 <= ex.code < 500 and ex.code != 408:        # a clear no: nothing was uploaded
                self.entry.update(state="refused")
                remember(self.entry)
                said = plain(ex.read(2000).decode("utf-8", "replace")).replace(SITE["key"] or "\0", "[hidden]")[:200]
                raise ValueError("%s said no to this upload (%d). %s" % (SITE["name"], ex.code, said))
            raise

    def refused(self, said):
        """For a site that says no inside a normal answer: nothing was uploaded, so it may be tried again."""
        self.entry.update(state="refused")
        remember(self.entry)
        raise ValueError("%s said no to this upload. %s" % (SITE["name"], plain(said).replace(SITE["key"] or "\0", "[hidden]")[:200]))

    def join(self, number):
        """For a site that says no because the book has an entry there already, and ours should be added to it. The person is asked first."""
        self.entry.update(state="refused")
        remember(self.entry)
        raise JoinFirst(str(number))


class JoinFirst(ValueError):
    pass


COVERS = {}                                                    # the covers shown on the page, by a random name


PLAYS = {}                                                     # audio files the page may play, by a random name
CAN_PLAY = {".mp3": "audio/mpeg", ".m4b": "audio/mp4", ".m4a": "audio/mp4", ".flac": "audio/flac", ".ogg": "audio/ogg", ".opus": "audio/ogg"}


def same_length(r, c):
    """Is this copy as long as the recording that was found, nearly to the minute? Two people never read a long book in the same time, so then it's that recording."""
    long = r["minutes"]
    if long < 180 or not c.get("minutes") or abs(long - c["minutes"]) > 1.6:
        return False
    mine = voices_in(c.get("narrator"))
    return not any(x is not c and x.get("minutes") and abs(long - x["minutes"]) < 6 and not any(same_person(v, mine) for v in voices_in(x.get("narrator"))) for x in r["choices"])


def things_to_tick(r):
    """Only what the helper can't work out from the files itself. The upload button stays off until each one is ticked."""
    d, c = r["details"], r["choices"][r["pick"]] if r["pick"] is not None else {}
    out = [{"text": "I've looked it over and it's right." if not r["problems"] else "I've looked it over and it's right, and I checked the points listed above."}]
    if r["kind"] == "Audiobook":
        who, said = d.get("narrator"), file_voices(r)
        if not (who and not said and who == c.get("narrator") and same_length(r, c)) and not any(same_person(v, voices_in(who)) or same_person(f, [v]) for v in said for f in voices_in(who)):
            first = next(f for f in files_of(r["path"]) if f.lower().endswith(AUDIO))
            play, kind = secrets.token_urlsafe(16), CAN_PLAY.get(os.path.splitext(first)[1].lower())
            if kind:
                PLAYS[play] = (first, kind)
            out.append({"text": "I played the first minute and heard that %s reads it." % who if who else "I played the first minute. If they said who reads it, I added the name under Change the details.", "play": play if kind else ""})
    else:
        out.append({"text": "I opened the book and looked at the start, the middle and the end. It's all there, and nobody's name or order number is in it."})
    numbers = re.findall(r"#0*(\d+(?:\.\d+)?)", d.get("series", ""))
    second = re.findall(r"(?<![\d.])0*(\d{1,3}(?:\.\d+)?)(?![\d.])", " | ".join((c.get("subtitle", ""), r.get("file_title", ""), r["name"])))      # like 10 Nemesis
    if numbers and not set(numbers) & set(second):             # nothing else agrees with this number
        out.append({"text": "I looked it up, and this book is %s." % d["series"], "why": "I found that number in only one place, so please make sure.", "author": True})
    return out


def prepare(r):
    """Shows the person what will be sent. Sends nothing."""
    if r["status"] != "ready":
        raise ValueError("Only green books can be uploaded.")
    with open(TEMPLATE, encoding="utf-8-sig") as fh:
        text = describe(r, fh.read())
    site, book = SITE["file"], for_site(r)
    if hasattr(site, "ready"):                                 # things the site file must ask its site first, like the categories
        try:
            site.ready(book, SITE["key"], site_get)
        except ValueError as ex:                               # the site file says what is wrong
            raise ValueError(str(ex) if type(ex) is ValueError and str(ex).endswith(".") else "%s didn't answer the way I expected. Nothing was sent." % SITE["name"])
        except Exception:
            raise ValueError("%s didn't answer. Nothing was sent, so you can try again later." % SITE["name"])
    name = site.name(book)
    entry = lost_entry(SITE["name"], name)
    if entry:                                                  # sent before without an answer: first find out if it arrived
        r["upload_note"] = ""
        return lose(r, entry)
    text = site.text(book) if hasattr(site, "text") else text
    cover, shown = cover_of(r), secrets.token_urlsafe(16)
    COVERS[shown] = cover
    wide, high = picture_size(cover)
    r["preview"] = {"name": name, "description": text, "site": SITE["name"], "size": "%.0f MB" % (r["size"] / 1048576), "cover": shown, "ticks": things_to_tick(r),
                    "fixed": bool(getattr(site, "NAME_FIXED", False)), "facts": site.shown(book) if hasattr(site, "shown") else [], "choices": site.choices(book) if hasattr(site, "choices") else None,
                    "small": "This cover is small (%d by %d). A bigger one looks better: put it in the book's folder as cover.jpg, then check your books again." % (wide, high) if 0 < max(wide, high) < 500 else ""}
    r["upload_note"] = ""


def seeding(ident):
    """None: not in qBittorrent. False: there, but not seeding with the tracker yet. True: all good."""
    q = settings()["qbit"].rstrip("/") + "/api/v2/torrents/"
    with urllib.request.urlopen(q + "info?hashes=" + ident, timeout=30) as a:
        t = json.loads(a.read())
    if not t:
        return None
    with urllib.request.urlopen(q + "trackers?hash=" + ident, timeout=30) as a:
        return t[0]["progress"] == 1 and any(x["status"] == 2 for x in json.loads(a.read()) if str(x["url"]).startswith("http"))


def to_qbittorrent(data, folder, tag):
    """Adds the site's torrent on top of the book, so it seeds from where it is. Waits up to 3 minutes for the tracker."""
    ident = hashlib.sha1(bencode(torrent_info(data))).hexdigest()
    site_post(settings()["qbit"].rstrip("/") + "/api/v2/torrents/add", {"savepath": folder, "tags": tag, "autoTMM": "false", "skip_checking": "true", "contentLayout": "Original"}, {"torrents": ("site.torrent", data, "application/x-bittorrent")}, None, 60, False)
    for _ in range(60):
        time.sleep(3)
        if seeding(ident):
            return


def in_program(ident):
    try:
        return bool(seeding(ident))
    except Exception:
        return False


def check_upload(r):
    """Looks at the finished upload the way a careful person would. Each line is good (True), not yet (None) or wrong (False)."""
    u, out = r["uploaded"], []
    try:
        found = [x for x in search_title(r, r["details"]) if x.get("link") == u["link"]]
        if not found:
            out.append((None, "It isn't in %s's search yet. That can take a few minutes, or staff may need to approve it first." % u["site"]))
        elif words(found[0].get("title") or found[0]["name"]) not in (words(u["name"]), words(u.get("title"))):      # some sites leave the author out
            out.append((False, "%s shows another name for it: %s. Open its page and look." % (u["site"], found[0]["name"])))
        else:
            out.append((True, "It's on %s with the right name." % u["site"]))
    except Exception:
        out.append((None, "%s didn't answer, so I couldn't look it up." % u["site"]))
    if u.get("fetch") and not in_program(u["fetch"]):
        out.append((None, "One step left: open its page, download the torrent there, and add it to your torrent program. Set the save place to %s" % u["folder"]))
    elif u.get("fetch"):
        out.append((True, "It's seeding."))
    elif not u["ident"]:
        out.append((False, "The torrent the site gave back isn't right, so it isn't seeding. Open its page and get the torrent by hand."))
    else:
        out.append((True, "The site's torrent matches your files."))
        try:
            state = seeding(u["ident"])
        except Exception:
            state = None
        out.append({True: (True, "It's seeding."), False: (None, "It's in qBittorrent, but the tracker hasn't answered yet."),
                    None: (False, 'It isn\'t seeding. In your torrent program, add "%s" from the Finished folder and set the save place to %s' % (u["file"], u["folder"]))}[state])
    out += [(None, "%s said: %s" % (u["site"], w)) for w in u.get("warnings") or []]
    u["checks"] = [{"ok": ok, "text": text} for ok, text in out]
    u["text"] = "Uploaded, and everything checks out." if all(ok for ok, _ in out) else "Uploaded, but something needs fixing:" if any(ok is False for ok, _ in out) else "Uploaded. Not everything is ready yet, so check again in a few minutes:"


LOST_WAIT, SEND_AGAIN = 30, 600                                # seconds: before looking a second time, and before a lost book may be sent again


def lost_entry(site, name, ident=""):
    """A book that was sent without ever getting a proper answer, or None."""
    return next((h for h in history() if h["site"] == site and h["state"] == "no answer" and (h["name"] == name or h["book"] == ident)), None)


def lose(r, entry, tries=1, info=None):
    """The book was sent, but nobody knows if it arrived. Nothing is sent from here: it only looks on the site."""
    said = entry.get("said")
    r["preview"], r["lost"] = None, {"site": entry["site"], "name": entry["name"], "book": entry["book"], "hits": [], "text": "", "state": "", "again": False,
                                     "why": "I sent this book on %s, but %s" % (entry["when"], '%s didn\'t give me its page. It answered: "%s".' % (entry["site"], said) if said else "%s didn't answer properly." % entry["site"])}
    find_lost(r, tries, info)


def find_lost(r, tries=1, info=None):
    lost, site = r["lost"], SITE["name"]
    entry = lost_entry(site, lost["name"], lost["book"])
    if not entry:
        r["lost"] = None
        return
    d, known = r["details"], entry.get("known")                # known: what was there before we sent ours. Older entries don't have it
    sent, title = words(entry["name"]), words(entry["name"].partition(" - ")[2])
    names = [words(a)[-1] for a in re.split(r"[,;&]", d.get("author", "")) if words(a)]
    for n in range(tries):
        if n:
            time.sleep(LOST_WAIT)
        keep, ok, hits, mine = r.get("site"), r["ok"], [], []
        try:
            for x in search_title(r, d):
                link = str(x.get("link") or "")
                same = words(x["name"]) == sent or (title and words(x.get("title") or x["name"]) == title and any(k in words(x.get("author")) for k in names))
                if same and not x.get("other") and link.startswith("https://") and link not in (known or []):
                    mine.append({"name": str(x["name"]), "link": link})
            if not mine:                                       # not under that exact name: is there anything like it that wasn't there before?
                check_site(r)
                s = r["site"] or {"state": "failed", "hits": []}
                hits = [h for h in s["hits"] if s["state"] == "there" and h["link"] and h["link"] not in (known or [])]
                mine = [h for h in hits if words(h["name"]) == sent]      # it turned up between the two searches
                state = "failed" if s["state"] not in ("none", "similar", "there") else "found" if hits else "none"
        except Exception:
            state = "failed"
        r["site"], r["ok"] = keep, ok
        judge(r)
        if len(mine) == 1 and known is not None:
            return landed(r, entry, mine[0]["link"], info)
        if mine or hits:
            state, hits = "found", mine or hits
            break
    old = time.time() - entry.get("sent", 0) >= SEND_AGAIN
    lost.update(state=state, hits=hits[:5], again=state == "none" and old, text={
        "failed": "%s isn't answering now, so I can't look if it arrived. Press Look again in a few minutes.",
        "found": "%s has this one now. Open it and look if it's your upload. If somebody else put it there, you can skip this book.",
        "none": "I looked on %s and it isn't there. " + ("Some sites hide a new upload until staff approve it, so look at your own uploads there too." if old else "It can take a few minutes, so press Look again in 10 minutes.")}[state] % site)


def landed(r, entry, link, info=None):
    """It did arrive. Write that down, and go on where the upload stopped."""
    site, file, theirs = SITE["name"], SITE["file"], b""
    if info is None:
        STATE["busy"] = "%s: it's on %s. Reading the book (big books take a few minutes)..." % (r["details"]["title"], site)
        info = torrent_info(make_torrent(r["path"], getattr(file, "ANNOUNCE", "") or read_text(tracker_file(site)) or settings()["tracker"], getattr(file, "SOURCE", "") or settings()["source"]))
    if hasattr(file, "torrent"):                               # the site file can get the site's own torrent. Without it, the person is told to download it
        try:
            theirs = file.torrent(link, SITE["key"], site_get)
            torrent_info(theirs)
        except Exception:
            theirs = b""
    entry.update(state="uploaded", link=link)
    remember(entry)
    r["lost"] = None
    finish_upload(r, entry["name"], link, theirs, info)


def upload_book(r, name, picked=(), join=""):
    site, say = SITE["name"], lambda t: STATE.update(busy="%s: %s" % (r["details"]["title"], t))
    if r["status"] != "ready" or not r.get("preview"):
        raise ValueError("Press Upload on the book first, so you can look it over.")
    if not 3 <= len(name) <= 200 or not name.isprintable() or re.search(r'[\\/:*?"<>|]', name):
        raise ValueError("That name has something in it that can't be used. Use letters, numbers, dots and dashes.")
    before = (r.get("site") or {}).get("hits", [])
    say("checking %s one last time..." % site)
    check_site(r)
    if r["site"]["state"] not in ("none", "similar", "there"):
        raise ValueError("%s didn't answer the last check, so I didn't upload it. Try again later." % site)
    if r["site"]["state"] == "there" and r["site"]["hits"] != before:
        r["ok"] = False
        judge(r)
    if r["status"] != "ready":
        r["preview"] = None
        raise ValueError("Something changed since you checked this book, so I didn't upload it. Please look at it again.")
    say("reading the book (big books take a few minutes)...")
    own = read_text(tracker_file(site))
    if getattr(SITE["file"], "OWN_TRACKER", False) and not own:      # never another site's address
        raise ValueError("I need your own %s tracker address first. Add it on the Sites page. Nothing was uploaded." % site)
    ours = make_torrent(r["path"], getattr(SITE["file"], "ANNOUNCE", "") or own or settings()["tracker"], getattr(SITE["file"], "SOURCE", "") or settings()["source"])
    info = torrent_info(ours)
    ident = hashlib.sha1(info[b"pieces"]).hexdigest()          # the same book, even if its folder is renamed
    for h in history():
        if h["site"] == site and h["state"] != "refused" and (h["book"] == ident or h["name"] == name):
            if h["state"] == "no answer":
                return lose(r, h, 1, info)
            raise ValueError("I already sent this one on %s so I won't send it again. %s" % (h["when"], h.get("link") or "Look for it on the site by hand."))
    say("getting the cover...")
    audio = [f for f in files_of(r["path"]) if f.lower().endswith(AUDIO)]
    up = Sender({"site": site, "book": ident, "name": name, "when": time.strftime("%d %b %Y %H:%M"), "sent": time.time(), "state": "", "link": "", "known": [h["link"] for h in r["site"]["hits"] if h["link"]]}, ours, COVERS.get(r["preview"].get("cover")) or cover_of(r), mediainfo_of(audio[0]) if audio else "")
    book = for_site(r, release_name=name, text=r["preview"]["description"], picked=list(picked), join=join)
    say("uploading...")
    try:
        got = SITE["file"].upload(book, SITE["key"], up)
        link, theirs = str(got["link"]), got["torrent"]
    except Exception as ex:
        if up.entry["state"] == "no answer":
            said = " ".join(plain(up.said).replace(own or "\0", "[hidden]").replace(SITE["key"] or "\0", "[hidden]").split())[:300]
            up.entry.update(said=said)
            remember(up.entry)
            say("no clear answer, so I'm looking if it arrived...")
            return lose(r, up.entry, 2, info)
        if isinstance(ex, urllib.error.HTTPError):
            raise ValueError("%s had a problem (error %d) before the book was sent. Nothing was uploaded, so you can try again later." % (site, ex.code))
        if isinstance(ex, JoinFirst):                          # nothing went up: show the person what is there and ask
            r["preview"]["join"] = {"number": str(ex), "name": name, "picked": list(picked)}
            return
        if isinstance(ex, ValueError):
            raise
        raise ValueError("Something went wrong before the book was sent (%s). Nothing was uploaded." % type(ex).__name__)
    up.entry.update(state="uploaded", link=link)
    remember(up.entry)
    finish_upload(r, name, link, theirs, info, got.get("warnings"))


def finish_upload(r, name, link, theirs, info, warnings=()):
    """The book is on the site. Save the site's torrent, start seeding and check everything."""
    site, say = SITE["name"], lambda t: STATE.update(busy="%s: %s" % (r["details"]["title"], t))
    folder = os.path.dirname(os.path.abspath(r["path"]))
    os.makedirs(FINISHED, exist_ok=True)
    file = os.path.join(FINISHED, safe("%s - %s" % (site, name), 180) + ".torrent")
    r["uploaded"], r["preview"] = {"link": link if link.startswith("https://") else "", "text": "Uploaded.", "site": site, "name": name, "ident": "", "file": os.path.basename(file), "folder": folder, "checks": [],
                                  "title": name.partition(" - ")[2], "warnings": [plain(w)[:200] for w in warnings or []]}, None
    if not theirs:                                             # the site doesn't hand its torrent over, so the person downloads it there
        r["uploaded"]["fetch"] = hashlib.sha1(bencode(info)).hexdigest()
        say("checking that everything went well...")
        return check_upload(r)
    try:                                                       # the book is on the site now, so whatever goes wrong here must end in the list below, not in an error
        with open(file, "wb") as fh:
            fh.write(theirs)
        if same_files(torrent_info(theirs), info):
            r["uploaded"]["ident"] = hashlib.sha1(bencode(torrent_info(theirs))).hexdigest()
            say("starting to seed...")
            to_qbittorrent(theirs, folder, site + " Upload")
    except Exception:
        pass
    say("checking that everything went well...")
    check_upload(r)


# ------------------------------------------------------------------ a whole list of books, one after the other
def gap():
    """Seconds between two books of a list. 0 when the site file doesn't say that the site is fine with lists."""
    return max(120, float(getattr(SITE["file"], "MANY", 0))) if can_upload() and getattr(SITE["file"], "MANY", 0) else 0


def list_books():
    """One list for the person to look over, with exactly what would go up. Sends nothing. Books that need an answer from the person are left out."""
    todo = [(k, r) for k, r in STATE["books"].items() if r["status"] == "ready" and not r.get("uploaded") and not r.get("lost") and not r["made"] and not r.get("refused")]
    books, out, names = [], [], {h["name"]: h for h in history() if h["site"] == SITE["name"] and h["state"] == "uploaded"}
    for i, (k, r) in enumerate(todo, 1):
        STATE["busy"] = "Getting book %d of %d ready to look over: %s" % (i, len(todo), r["details"]["title"])
        why = ""
        try:
            prepare(r)
            p = r["preview"]
            if not p:
                why = "I sent this one before and don't know yet if it arrived. Look at it under Please check."
            elif r.get("alone"):
                why = r["alone"]
            elif (p["choices"] or {}).get("one") or r["kind"] != "Audiobook":
                why = "It has a question only you can answer, so upload it by itself."
            elif p["name"] in names:
                why = "You already uploaded it on %s." % names[p["name"]]["when"]
            elif any(p["name"] == b["name"] for b in books):
                why = "It's the same as another book in this list."
            else:
                audio = [f for f in files_of(r["path"]) if f.lower().endswith(AUDIO)]
                if audio:
                    mediainfo_of(audio[0])                     # some books can't go up because of what is in here
                d = r["details"]
                books.append({"id": k, "path": r["path"], "title": d["title"], "author": d.get("author", ""), "narrator": d.get("narrator", ""), "series": d.get("series", ""), "name": p["name"], "description": p["description"],
                              "cover": p["cover"], "size": p["size"], "small": bool(p["small"]), "asks": p["ticks"][1:], "kinds": p["choices"], "facts": p["facts"], "hits": (r.get("site") or {}).get("hits") or []})
        except Exception as ex:
            why = str(ex) if isinstance(ex, ValueError) else "Something went wrong with this one (%s)." % type(ex).__name__
        finally:
            r["preview"] = None
        if why:
            out.append({"title": r["details"]["title"], "why": why})
    STATE["many"] = {"state": "list", "no": secrets.token_urlsafe(6), "site": SITE["name"], "minutes": round(gap() / 60), "books": books, "out": out, "done": 0, "of": 0, "stop": False, "text": "", "skipped": []}


def running():
    """The list that is going up now, or None."""
    return RUN["many"] if RUN["many"] and RUN["many"]["state"] == "run" else None


def start_list(m, chosen):
    """Sends the list on its own, with its own site and its own books, so the person can go on with another site."""
    site, state = dict(SITE), dict(STATE, busy="Getting ready...", error="", pasted=list(PASTED))
    m.update(state="run", of=len(chosen))
    RUN.update(many=m, state=state)

    def work():
        SITE.mine.d, STATE.mine.d = site, state
        send_list(m, chosen)
    threading.Thread(target=work, daemon=True).start()


def may_go_on(what, q):
    """While a list is going up, another site can be checked. Anything that could touch the list, or upload to a second site, has to wait."""
    m = running()
    if not m:
        return
    here, wait = RUN["state"]["books"] is STATE["books"], "until your %s list has finished. Or press Stop at the top." % m["site"]
    if here and what in ("search", "pick", "ok", "edit", "prepare", "cancel", "upload", "join", "recheck", "lost", "paste", "make", "many"):
        raise ValueError("These books can't be changed " + wait)
    if what in ("prepare", "upload", "join", "lost", "many"):
        raise ValueError("You can check this site now, but not upload to it " + wait)
    if what == "scan" and str(q.get("site") or "") == m["site"]:
        raise ValueError("Your %s list is still going up. Pick another site to check, or wait until it has finished." % m["site"])
    if what == "tidymove" or what == "removesite" and q.get("sure") is True:
        raise ValueError("This has to wait " + wait)


def hold(m, until, text):
    """Waits, and shows how long still. False when the person pressed Stop."""
    while not m["stop"] and time.time() < until:
        left = max(0, round(until - time.time()))
        STATE["busy"] = text % ("%d:%02d" % divmod(left, 60))
        time.sleep(1)
    return not m["stop"]


def all_good(r):
    return bool(r.get("uploaded")) and all(c["ok"] for c in r["uploaded"]["checks"])


def send_one(r, b):
    """Uploads one book of the list, as the person saw it. Returns "" when it went well, "there" when the site has it by now, or else why it stopped."""
    if (r.get("site") or {}).get("state") == "there" and r["status"] != "ready":
        return "there"
    if (r.get("site") or {}).get("state") == "failed":
        return "%s isn't answering" % SITE["name"]
    if STATE["books"].get(b["id"]) is not r or r["path"] != b["path"] or r["status"] != "ready" or r.get("uploaded") or r.get("lost"):
        return "it changed since you looked at the list"
    r["upload_note"] = ""
    try:
        prepare(r)
        p = r["preview"]
        if p and (p["name"], p["description"], p["facts"]) != (b["name"], b["description"], b["facts"]) or p and [t["text"] for t in p["ticks"][1:]] != [t["text"] for t in b["asks"]]:
            return "it changed since you looked at the list"
        if p:
            upload_book(r, p["name"], b.get("picked") or ())
    except ValueError as ex:
        r["upload_note"] = str(ex)
        return "there" if (r.get("site") or {}).get("state") == "there" and r["status"] != "ready" else str(ex)
    finally:
        joined = (r.get("preview") or {}).get("join")
        r["preview"] = None
        keep_checked()
    if r.get("lost"):
        return "%s didn't answer properly. Look at it under Please check" % SITE["name"]
    if joined:                                                 # nothing went up. It has to be asked, so the list goes on without it
        r["alone"] = "%s has an entry for this book already, maybe the e-book. Upload it by itself, and you can look at the entry first." % SITE["name"]
        return "alone"
    if not r.get("uploaded"):
        return "it needs an answer from you first"
    wrong = [c["text"] for c in r["uploaded"]["checks"] if c["ok"] is False]
    wrong += ["%s says: %s" % (SITE["name"], w) for w in r["uploaded"]["warnings"]]
    return "it's uploaded, but: " + wrong[0] if wrong else ""


def send_list(m, chosen):
    """Sends the books the person said yes to, with a pause between them. Anything odd stops it, and the rest stays ready."""
    last, why, every, alone = None, "", gap(), []
    try:
        for n, b in enumerate(chosen, 1):
            r = STATE["books"].get(b["id"])
            if r is None:
                why = "%s: it isn't on the page any more" % b["title"]
                break
            said = None                                        # None: this one wasn't tried
            for look in range(4):                              # a site that is away for a moment gets a few more chances. Nothing was sent then
                sent = max([h.get("sent") or 0 for h in history() if h["site"] == m["site"]] + [0])
                from_then = time.time() if look else min(sent, time.time())
                if not hold(m, from_then + every, "Book %d of %d goes up in %%s: %s" % (n, len(chosen), b["title"].replace("%", "%%"))):
                    break
                if last and not all_good(last):                # the one before must be right before the next one goes
                    check_upload(last)
                    if not all_good(last):
                        why = "%s: %s" % (last["details"]["title"], next(c["text"] for c in last["uploaded"]["checks"] if not c["ok"]))
                        break
                if look:
                    check_site(r)                              # so the book is green again if the site is back
                said = send_one(r, b)
                away = said and not r.get("uploaded") and not r.get("lost") and (r.get("site") or {}).get("state") == "failed"
                if not away:
                    break
            if said is None:
                break
            if said == "there":
                m["skipped"].append(b["title"])
                continue
            if said == "alone":
                alone.append(b["title"])
                continue
            if r.get("uploaded"):
                m["done"] += 1
                last = r
            if said:
                why = "%s: %s" % (b["title"], said)
                break
        if last and not why and not m["stop"] and not all_good(last):
            hold(m, time.time() + 60, "Checking the last book in %s")
            check_upload(last)
    except Exception as ex:
        why = "something went wrong (%s)" % type(ex).__name__
    finally:
        up = "%d %s uploaded." % (m["done"], "book is" if m["done"] == 1 else "books are")
        left = len(chosen) - m["done"] - len(m["skipped"]) - len(alone)
        if m["skipped"]:
            up += " Left out, because %s has them by now: %s." % (m["site"], ", ".join(m["skipped"]))
        if alone:
            up += " Upload %s by itself, because %s has an entry for it already and you need to look at it first." % (alone[0], m["site"]) if len(alone) == 1 else " Upload these one at a time, because %s has an entry for them already and you need to look at it first: %s." % (m["site"], ", ".join(alone))
        if why:
            up += " I stopped at " + why.rstrip(".") + "."
        elif m["stop"] and left:
            up += " Stopped, as you asked."
        m.update(state="end", ok=not why, text=up + (" %d %s not sent." % (left, "book was" if left == 1 else "books were") if left else ""))
        keep_checked()


# ------------------------------------------------------------------ tidying up: books that are of no more use here
def torrent_paths(folder):
    """Every place inside this folder that a torrent in qBittorrent uses. An error when that can't be known for sure."""
    q, inside = settings()["qbit"].rstrip("/") + "/api/v2/torrents/", book_key(folder) + os.sep
    try:
        with urllib.request.urlopen(q + "info", timeout=30) as a:
            all_of_them = json.loads(a.read())
        out = set()
        for t in all_of_them:
            place, save = book_key(t["content_path"] or t["save_path"]), book_key(t["save_path"])
            if place.startswith(inside):
                out.add(place)
            elif inside.startswith(place.rstrip(os.sep) + os.sep) or inside.startswith(save.rstrip(os.sep) + os.sep):      # its files lie loose: look at each one
                if place != save and not inside.startswith(place.rstrip(os.sep) + os.sep):
                    continue                                   # a torrent with its own folder, somewhere else
                with urllib.request.urlopen(q + "files?hash=" + t["hash"], timeout=30) as a:
                    out |= {p for p in (book_key(os.path.join(save, f["name"])) for f in json.loads(a.read())) if p.startswith(inside)}
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError("I can't ask qBittorrent which books are seeding, so I can't tell which ones are safe to move. Start qBittorrent, then try again.")
    if not out:                                                # another torrent program, or one that knows this folder by another name
        raise ValueError("qBittorrent isn't using any book in this folder, as far as I can see. So I can't tell what is safe to move, and I left everything alone.")
    return out


def in_use(book, places):
    b = book_key(book)
    return any(p == b or p.startswith(b + os.sep) or b.startswith(p + os.sep) for p in places)


def tidy_list(folder):
    """The books in this folder that no torrent uses and that were checked on a site before. "done": every site in the person's list has it already."""
    places, known, sites, out = torrent_paths(folder), checked(), site_names(), []
    for path in find_books(folder):
        was = known.get(book_key(path)) or {}
        if path == folder or in_use(path, places) or not any(s in sites for s in was.get("sites") or {}):      # not checked yet: it may have just arrived
            continue
        if any(f.lower().endswith(UNFINISHED) for f in files_of(path)):
            continue
        has, free, rest, mine = [], [], [], []
        for s in sites:
            h = was["sites"].get(s) or {}
            state = (h.get("site") or {}).get("state")
            if h.get("uploaded"):
                mine.append(s)
            elif state == "there" and not h.get("ok"):
                has.append(s)
            elif state in ("none", "similar", "there"):
                free.append(s)
            else:
                rest.append(s)
        text = ["You uploaded it to %s, but it isn't in qBittorrent any more." % " and ".join(mine)] if mine else []
        text += ["Already on %s." % ", ".join(has)] if has else []
        text += ["%s didn't have it, so it could still go up there." % ", ".join(free)] if free else []
        text += ["Not checked on %s." % ", ".join(rest)] if rest else []
        out.append({"path": path, "name": os.path.relpath(path, folder), "text": " ".join(text), "done": bool(has) and not (free or rest or mine), "size": "%.0f MB" % (sum(os.path.getsize(f) for f in files_of(path)) / 1048576)})
    return out


def tidy_place(folder):
    """Next to the books' folder, so on the same drive. Never inside it, or the books would be checked again."""
    folder = os.path.abspath(folder)
    if os.path.dirname(folder) == folder:
        raise ValueError("Pick the folder with your books, not a whole drive.")
    return folder + " - Not Needed"


def tidy_move(folder, names):
    """Moves the ticked books. qBittorrent is asked again first. Nothing is ever deleted or replaced."""
    to, now, moved, left = tidy_place(folder), {b["name"]: b["path"] for b in tidy_list(folder)}, [], []
    for name in names:
        if name not in now:
            left.append(name)
            continue
        new = os.path.join(to, name)
        try:
            if os.path.exists(new):
                raise OSError
            os.makedirs(os.path.dirname(new), exist_ok=True)
            os.rename(now[name], new)
            moved.append(now[name])
        except OSError:
            left.append(name)
    for i in [i for i, r in STATE["books"].items() if r["path"] in moved]:
        del STATE["books"][i]
    text = "Moved %d book%s to %s. Look there first, then delete what you don't want yourself." % (len(moved), "" if len(moved) == 1 else "s", to) if moved else "Nothing was moved."
    return text + (" I left these alone, because they're open, in use, or already in there: %s." % ", ".join(left) if left else "")


# ------------------------------------------------------------------ jobs run behind the page
def job(label, work):
    with LOCK:
        if STATE["busy"]:
            raise ValueError("Please wait, I'm still busy.")
        STATE["busy"], STATE["error"] = label, ""

    def run():
        try:
            work()
            keep_checked()
        except Exception as ex:                                # shown on the page instead of vanishing
            STATE["error"] = "Something went wrong: %s" % (ex if isinstance(ex, (OSError, ValueError)) else repr(ex))
        finally:
            STATE["busy"] = ""
    threading.Thread(target=run, daemon=True).start()


# ------------------------------------------------------------------ remembering checked books, so only new or changed ones are read
SOUND = 2                                                      # make this one higher when the sound files must be read again. That only takes a moment, nothing is asked on the internet
FIND = 2                                                       # make this one higher when finding a book got better: books without a match are then looked up again
CHECK = 1                                                      # make this one higher when books must be read again after a change in this program
LOOK = 4                                                       # make this one higher when the search on a site got better: old "not found" answers are then asked again
WEEK = 7 * 86400
FOR_SITE = ("ok", "made", "note", "uploaded", "lost", "site", "asked", "look", "pasted")  # different for each site
FOR_NOW = ("path", "preview", "upload_note", "pasted_before", "problems", "status", "refused", "before", "mine", "print") + FOR_SITE


def checked():
    try:
        with open(CHECKED, encoding="utf-8") as fh:
            d = json.load(fh)
        return {k: b for k, b in d.items() if isinstance(b, dict) and isinstance(b.get("sites"), dict)} if isinstance(d, dict) else {}
    except (OSError, ValueError):                              # no list, or a damaged one: just check the books again
        return {}


def write_checked(d):
    with open(CHECKED + ".new", "w", encoding="utf-8") as fh:
        json.dump(d, fh, ensure_ascii=False)
    os.replace(CHECKED + ".new", CHECKED)


def book_key(path):
    return os.path.normcase(os.path.abspath(path))


def print_of(path, floor):
    """Changes when a file in the book is added, removed or changed."""
    rows = []
    for f in files_of(path):
        s = os.stat(f)
        rows.append([os.path.relpath(f, path), s.st_size, int(s.st_mtime)])
    return hashlib.sha1(json.dumps([CHECK, floor, rows]).encode("utf-8")).hexdigest()


def keep_checked():
    """Saves what is known about the books on the page. It only saves time, so trouble here never stops anything."""
    try:
        with LOCK:
            d = checked()
            for r in list(STATE["books"].values()):
                if not r.get("print") or r.get("unfinished") or (r["down"] and r["pick"] is None and not r["ok"]):      # not looked up yet: try again next time
                    continue
                was = d.get(book_key(r["path"])) or {}
                sites = dict(was.get("sites") or {}) if was.get("print") == r["print"] else {}
                sites[SITE["name"]] = {k: r.get(k) for k in FOR_SITE}
                d[book_key(r["path"])] = {"print": r["print"], "book": {k: v for k, v in r.items() if k not in FOR_NOW}, "sites": sites}
            write_checked(d)
    except Exception:
        pass


def forget_site(name):
    with LOCK:
        d = checked()
        if any(name in (b.get("sites") or {}) for b in d.values()):
            for b in d.values():
                (b.get("sites") or {}).pop(name, None)
            write_checked(d)


def remembered(path, was, mark):
    """The book as it was left last time, or None. Only the site is asked again, when that is needed."""
    if not was or was.get("print") != mark:
        return None
    here = (was.get("sites") or {}).get(SITE["name"]) or {}
    r = dict(was["book"], path=path, preview=None, upload_note="", ok=bool(here.get("ok")), uploaded=here.get("uploaded"), lost=here.get("lost"), made="", note="", site=None, asked=here.get("asked"), look=here.get("look"), print=mark)
    if here.get("made") and os.path.isdir(here["made"]):       # when the person threw the made files away, they can be made again
        r["made"], r["note"] = here["made"], here.get("note") or ""
    s = here.get("site") or {}
    have = own(r)
    if r["pick"] is None and r.get("find") != FIND and not (have or r["ok"] or r["uploaded"] or r["lost"] or r["made"] or r.get("hard")):
        return None
    if r.get("kind") == "Audiobook" and r.get("sound") != SOUND and not (have or r["uploaded"] or r["lost"] or r["made"] or r.get("hard")):
        t, was_file = {"name": r["name"], "hard": [], "file": [], "title": "", "author": ""}, r.get("file") or []
        read_audio([f for f in files_of(path) if f.lower().endswith(AUDIO)], t, float(settings()["min_kbps"] or 0))
        if "sound" in t and not t["hard"]:
            r.update(kbps=t["kbps"], sound=SOUND, file=t["file"] + [x for x in was_file if x.startswith("There is an audiobook and an ebook")])
            r["ok"] = r["ok"] and r["file"] == was_file        # something new to look at
    new = (have and not s.get("own")) or (s.get("own") and not have and OWN["site"] == SITE["name"])      # started or stopped seeding it since last time
    looked = here.get("look") == LOOK or (here.get("look") == 3 and not re.search(r"['\u2019]", (r.get("details") or {}).get("title") or ""))      # from 3 to 4 only titles with a ' changed
    could = s.get("state") == "byhand" and not by_hand(SITE["file"])      # it can be searched now, and it couldn't last time
    if r["uploaded"] or (r["made"] and not could) or (s.get("state") == "there" and not new) or (not new and s.get("state") in ("none", "similar") and looked and 0 <= time.time() - (r["asked"] or 0) < WEEK):
        r["site"] = here.get("site")
    else:
        check_site(r)                                          # another site, or it's a while ago
        if (r["site"] or {}).get("state") == "there" and r["site"]["hits"] != s.get("hits"):
            r["ok"] = False                                    # somebody put it there since the person looked
        if r["site"] and r["site"]["state"] == "byhand":       # what was in the results pasted last time
            r["pasted_before"], r["site"]["looked_before"] = here.get("pasted") or [], bool(s.get("looked")) and 0 <= time.time() - (r["asked"] or 0) < WEEK
    judge(r)
    if r["uploaded"] and not all(c["ok"] for c in r["uploaded"].get("checks") or [{"ok": False}]):
        check_upload(r)                                        # it wasn't finished last time, so look again
    if r["lost"]:
        find_lost(r)                                           # maybe it has turned up by now
    r["before"] = bool(r["uploaded"] or r["made"] or ((r["site"] or {}).get("state") == "there" and not r["ok"]))
    return r


AGAIN = 20                                                     # seconds to wait before asking a site again that didn't answer


def ask_again(me):
    """After a check: the books that got no answer are asked once more, and a second time if needed. Stops when the site really is away."""
    for _ in range(2):
        todo = [r for r in STATE["books"].values() if (r.get("site") or {}).get("state") == "failed" and not r.get("uploaded") and not r.get("lost")]
        if not todo:
            return
        STATE["busy"] = "%s didn't answer for %d book%s. I'll ask again in a moment" % (SITE["name"], len(todo), "" if len(todo) == 1 else "s")
        until, silent = time.time() + AGAIN, 0
        while time.time() < until and not me["stop"]:
            time.sleep(0.2)
        for i, r in enumerate(todo, 1):
            if me["stop"]:
                me["text"] = "You stopped the check. All the books are read, but %s didn't answer for some of them yet." % SITE["name"]
                return
            STATE["busy"] = "Asking %s again, book %d of %d: %s" % (SITE["name"], i, len(todo), r["name"])
            keep = r["ok"]
            check_site(r)
            r["ok"] = keep and not (r["site"] or {}).get("hits")
            judge(r)
            silent = silent + 1 if r["site"]["state"] == "failed" else 0
            if silent == 3:
                return


def scan(folder, fresh=False):
    books = find_books(folder)
    if not books and any(f.lower().endswith(AUDIO + EBOOK) for f in files_of(folder)):
        books = [folder]
    floor = float(settings()["min_kbps"] or 0)
    if not books:
        raise ValueError("I didn't find any books in that folder.")
    old, saved = checked(), time.time()
    me = STATE["scan"] or {"stop": False}
    look_at_own()
    for i, b in enumerate(books, 1):
        if me["stop"]:                                         # the person pressed Stop. What was found so far stays
            me["text"] = "You stopped the check. %d of %d books are checked so far." % (i - 1, len(books))
            break
        STATE["busy"] = "Checking book %d of %d%s: %s" % (i, len(books), " (and on %s)" % SITE["name"] if SITE["name"] else "", os.path.basename(b))
        try:
            if os.path.isdir(b):
                os.listdir(b)                                  # a locked folder must not look like an empty one
            mark, was = print_of(b, floor), old.get(book_key(b))
            try:
                r = None if fresh else remembered(b, was, mark)
            except Exception:                                  # anything odd in the list: read the book again
                r = None
            STATE["again"] += r is not None
            if r is None:
                r = dict(read_book(b, floor), print=mark)
                if was and was.get("print") == mark:           # it was uploaded, whatever else is checked again
                    r["uploaded"] = ((was.get("sites") or {}).get(SITE["name"]) or {}).get("uploaded")
                    r["lost"] = ((was.get("sites") or {}).get(SITE["name"]) or {}).get("lost")
        except Exception as ex:                                # one odd book must not stop the rest, and must never look ready
            r = {"path": b, "name": os.path.basename(b), "kind": "?", "status": "bad", "problems": ["I'm not allowed to open this one, so I skipped it. If it's a book, change the folder's permissions so you can read it." if isinstance(ex, PermissionError) else "I couldn't check this one (%s). Please look at it by hand." % type(ex).__name__],
                 "choices": [], "pick": None, "ok": False, "made": "", "note": "", "details": {}, "minutes": 0, "kbps": 0, "size": 0}
        with LOCK:
            STATE["books"][str(i)] = r
        if time.time() - saved > 20:                           # so closing the window halfway doesn't lose it all
            keep_checked()
            saved = time.time()
    if not me["stop"]:
        ask_again(me)


def make_all():
    s = settings()
    with open(TEMPLATE, encoding="utf-8-sig") as fh:
        template = fh.read()
    if SITE["name"]:                                           # never put one site's private address in a torrent meant for another
        s = dict(s, tracker=read_text(tracker_file(SITE["name"])) or getattr(SITE["file"], "ANNOUNCE", ""), source=getattr(SITE["file"], "SOURCE", ""), place="for %s yet. Add it on the Sites page" % SITE["name"])
    todo = [r for r in STATE["books"].values() if r["status"] == "ready" and not r["made"] and not r.get("uploaded")]
    if not todo:
        raise ValueError("There are no ready books left to make files for.")
    for i, r in enumerate(todo, 1):
        STATE["busy"] = "Making files for book %d of %d: %s" % (i, len(todo), r["details"]["title"])
        make(r, s, template)


def api(what, q):
    if what != "many" or q.get("do") not in ("stop", "close"):
        may_go_on(what, q)
    book = STATE["books"].get(str(q.get("id")))
    if what in ("search", "pick", "ok", "edit", "prepare", "cancel", "upload", "join", "recheck", "lost") and (not book or STATE["busy"]):
        raise ValueError("Please wait, I'm still busy." if book else "I can't find that book. Press Check books again.")
    if what in ("search", "pick", "ok", "edit", "upload", "join"):
        book["before"] = False                                 # the person is working on it now
    if what == "state":
        keep = ("name", "kind", "status", "problems", "choices", "pick", "ok", "made", "note", "details", "minutes", "kbps", "format", "title", "author", "site", "preview", "upload_note", "uploaded", "lost", "refused", "before", "mine")
        books = {k: dict({x: r.get(x) for x in keep}, pasted=r.get("pasted") or []) for k, r in list(STATE["books"].items())}
        return {"busy": STATE["busy"], "error": STATE["error"], "folder": STATE["folder"], "again": STATE["again"], "scan": STATE["scan"], "upload": SITE["name"] if can_upload() else "", "every": round(gap() / 60), "many": STATE["many"] if (STATE["many"] or {}).get("state") == "list" else None,
                "run": dict({k: RUN["many"].get(k) for k in ("site", "state", "done", "of", "stop", "text", "ok")}, busy=RUN["state"]["busy"], here=RUN["state"]["books"] is STATE["books"]) if RUN["many"] else None, "rules": {"name": SITE["name"], "text": SITE["rules"]["text"]} if SITE["name"] else None, "books": books}
    if what == "many":                                         # a whole list at once, only on sites that are fine with it
        m, do = STATE["many"], q.get("do")
        if do == "stop":                                       # the book that is going up now is finished first
            if running():
                RUN["many"]["stop"] = True
            return {}
        if do == "close" and q.get("run"):                     # the person has read how the list ended
            if RUN["many"] and not running():
                if STATE["many"] is RUN["many"]:
                    STATE["many"] = None
                RUN["many"] = None
            return {}
        if STATE["busy"]:
            raise ValueError("Please wait, I'm still busy.")
        if do == "close":
            STATE["many"] = None
            return {}
        if not gap():
            raise ValueError("This site takes one book at a time.")
        if do == "list":
            job("Getting your list ready...", list_books)
            return {}
        if do != "go" or not m or m["state"] != "list" or m["site"] != SITE["name"] or q.get("no") != m["no"]:
            raise ValueError("Press Upload all ready books again, so you can look them over first.")
        chosen = [b for b in m["books"] if b["id"] in (q.get("ids") or [])]
        if not chosen:
            raise ValueError("Tick at least one book.")
        for b in chosen:                                       # the kinds of story, on sites that ask for them
            if b["kinds"]:
                said = (q.get("kinds") or {}).get(b["id"]) or []
                b["picked"] = [x for x in b["kinds"]["options"] if x in said]
                if len(b["picked"]) < b["kinds"]["least"]:
                    raise ValueError("%s: %s" % (b["title"], b["kinds"]["text"]))
        start_list(m, chosen)
        return {}
    if what == "scanstop":                                     # the book it is on now is finished first
        if STATE["scan"] and STATE["scan"]["on"]:
            STATE["scan"]["stop"] = True
        return {}
    if what == "icon":                                         # asked once, on the first page
        if q.get("yes") is True:
            add_icon()
        save_settings({"icon": "asked"})
        return {}
    if what == "news":                                         # the person has read it
        save_settings({"news": news()[0][0] if news() else ""})
        return {}
    if what in ("tidy", "tidymove"):
        if STATE["busy"]:
            raise ValueError("Please wait, I'm still busy.")
        p = str(q.get("path") or "").strip().strip('"')
        if not os.path.isdir(p):
            raise ValueError("I can't find that folder. Use the Choose folder button.")
        p = os.path.abspath(p)
        to = tidy_place(p)
        if what == "tidymove":
            return {"text": tidy_move(p, [str(n) for n in q.get("names") or []])}
        return {"to": to, "books": [{k: b[k] for k in ("name", "text", "done", "size")} for b in tidy_list(p)]}
    if what == "forgettracker":
        save_settings({"tracker": ""})
        return {}
    if what == "settings":
        if q.get("save"):
            new = {"min_kbps": max(0, int(q.get("min_kbps") or 0)), "source": str(q.get("source") or "").strip()}
            if str(q.get("tracker") or "").strip():
                if not re.match(r"(https?|udp)://\S+$", q["tracker"].strip()):
                    raise ValueError("The tracker address should start with https:// or http://")
                new["tracker"] = q["tracker"].strip()
            save_settings(new)
            if str(q.get("template") or "").strip():
                with open(TEMPLATE, "w", encoding="utf-8") as fh:
                    fh.write(q["template"])
        s = settings()
        with open(TEMPLATE, encoding="utf-8-sig") as fh:
            t = fh.read()
        return {"has_tracker": bool(s["tracker"]), "source": s["source"], "min_kbps": s["min_kbps"], "folder": s["folder"], "template": t, "sites": site_names(), "site": s["site"], "keys": [n for n in site_names() if saved_key(n)], "ready": ready_sites(), "kinds": site_kinds(), "news": unseen_news(), "newer": NEWER, "newer_link": "" if os.path.isdir(READY) else HOME, "offer_icon": not s["icon"] and bool(desktop_icon()) and not os.path.exists(desktop_icon())}      # the address itself is never sent back
    if what in ("addsite", "addfile"):
        if STATE["busy"]:
            raise ValueError("Please wait, I'm still busy.")
        os.makedirs(SITES, exist_ok=True)
        return add_own_site(q) if what == "addsite" else {"name": add_site_file(str(q.get("file") or ""), str(q.get("text") or ""))}
    if what == "ready":
        if STATE["busy"]:
            raise ValueError("Please wait, I'm still busy.")
        if q.get("do") not in ("add", "newer", "rules"):
            raise ValueError("Unknown request.")
        return add_ready(str(q.get("name") or ""), q["do"])
    if what == "sitetracker":                                  # saved or deleted, never sent back to the page
        name, address = str(q.get("name") or ""), str(q.get("tracker") or "").strip()
        if name not in site_names():
            raise ValueError("Pick a site first.")
        if q.get("forget"):
            if os.path.exists(tracker_file(name)):
                os.remove(tracker_file(name))
            return {"text": "The address is deleted."}
        if not re.fullmatch(r"(https?|udp)://\S+", address):
            raise ValueError("The tracker address should start with https:// or http://")
        with open(tracker_file(name) + ".new", "w", encoding="utf-8") as fh:
            fh.write(address)
        os.replace(tracker_file(name) + ".new", tracker_file(name))
        return {"text": "Saved. It's only used for %s." % name}
    if what == "removesite":
        if STATE["busy"]:
            raise ValueError("Please wait, I'm still busy.")
        return remove_site(str(q.get("name") or ""), q.get("sure") is True)
    if what == "paste":
        if STATE["busy"]:
            raise ValueError("Please wait, I'm still busy.")
        if not q.get("forget"):
            text = compare_pasted(str(q.get("text") or ""))
            keep_checked()
            return {"text": text}
        PASTED.clear()
        for r in STATE["books"].values():
            if (r.get("pasted") or (r.get("site") or {}).get("state") == "byhand") and not r.get("uploaded"):
                r["pasted"] = r["pasted_before"] = []
                (r.get("site") or {}).pop("looked_before", None)
                judge(r)
        keep_checked()
        return {}
    if what == "rules":
        name = str(q.get("name") or "")
        if name not in site_names():
            raise ValueError("Pick a site first.")
        if q.get("save"):
            save_rules(name, rules_from(q))
        return site_rules(name)
    if what in ("testkey", "savekey"):                         # a saved key is never sent back to the page
        name, key = str(q.get("name") or ""), typed_key(q)
        if STATE["busy"]:
            raise ValueError("Please wait, I'm still busy.")
        if name not in site_names():
            raise ValueError("Pick a site first.")
        if what == "testkey":
            ok, text = test_site(name, key)
            return {"ok": ok, "text": text}
        if not key:
            raise ValueError("Paste your key in the box first.")
        with open(key_file(name) + ".new", "w", encoding="utf-8") as fh:
            fh.write(key)
        os.replace(key_file(name) + ".new", key_file(name))
        return {"ok": True, "text": "Saved. You can pick %s when you check your books." % name}
    if what == "browse":
        p = str(q.get("path") or "")
        if not p or not os.path.isdir(p):
            roots = [c + ":\\" for c in "CDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.isdir(c + ":\\")] if os.name == "nt" else [os.path.expanduser("~"), "/"]
            return {"path": "", "up": "", "folders": [{"name": r, "path": r} for r in roots]}
        p = os.path.abspath(p)
        up = os.path.dirname(p)
        try:
            kids = sorted((e.name for e in os.scandir(p) if e.is_dir() and not e.name.startswith((".", "$"))), key=str.lower)
        except OSError:
            raise ValueError("I'm not allowed to look in that folder.")
        return {"path": p, "up": "" if up == p else up, "folders": [{"name": k, "path": os.path.join(p, k)} for k in kids]}
    if what == "scan":
        p = str(q.get("path") or "").strip().strip('"')
        if not os.path.isdir(p):
            raise ValueError("I can't find that folder. Use the Choose folder button.")
        if STATE["busy"]:
            raise ValueError("Please wait, I'm still busy.")
        use_site(str(q.get("site") or ""))
        me = {"stop": False, "on": True, "text": ""}

        def work():
            STATE["scan"] = me
            STATE["books"], STATE["folder"], STATE["again"], STATE["many"] = {}, p, 0, None
            PASTED.clear()
            save_settings({"folder": p, "site": SITE["name"]})
            try:
                scan(p, q.get("fresh") is True)
            finally:
                me["on"] = False
        job("Looking for books...", work)
    elif what == "search":
        title, author = str(q.get("title") or "").strip(), str(q.get("author") or "").strip()
        if not title:
            raise ValueError("Type a title first.")

        def work():
            book.update(title=title, author=author, asin="", name_author="", name_title="")
            look_up(book)
            check_site(book)
        job("Searching for %s..." % title, work)
    elif what == "pick":
        n = q.get("n")
        choose(book, int(n) if n is not None and 0 <= int(n) < len(book["choices"]) else None)
        if SITE["name"]:
            job("Checking %s..." % SITE["name"], lambda: check_site(book))
    elif what == "ok":
        if book["status"] in ("bad", "wait"):
            raise ValueError("This one can't be used until its files are fixed.")
        book["ok"] = bool(q.get("ok"))
        judge(book)
    elif what == "edit":
        old, book["preview"] = (book["details"].get("title"), book["details"].get("author")), None
        book["details"].update({k: str(v).strip() for k, v in (q.get("details") or {}).items() if k in FIELDS and k != "cover"})
        judge(book)
        if SITE["name"] and old != (book["details"]["title"], book["details"]["author"]):
            book["ok"] = False
            job("Checking %s..." % SITE["name"], lambda: check_site(book))
    elif what == "recheck":
        if not book.get("uploaded") or SITE["name"] != book["uploaded"]["site"]:
            raise ValueError("Pick the same site again first, then check your books.")
        job("Checking your upload...", lambda: check_upload(book))
    elif what == "lost":                                       # sent, but never got an answer
        lost, do = book.get("lost"), q.get("do")
        if not lost or SITE["name"] != lost["site"]:
            raise ValueError("Pick the same site again first, then check your books.")
        if do == "mine" and q.get("link") not in [h["link"] for h in lost["hits"]] or do not in ("look", "mine", "again"):
            raise ValueError("Press Look again first.")

        def work():
            book["upload_note"] = ""
            if do == "mine":
                return landed(book, lost_entry(lost["site"], lost["name"], lost["book"]), q["link"])
            find_lost(book)
            if do == "again" and (book["lost"] or {}).get("again"):      # looked once more just now, and it really isn't there
                remember(dict(lost_entry(lost["site"], lost["name"], lost["book"]), state="refused"))
                book["lost"], book["upload_note"] = None, "OK, it isn't there. Press Upload when you want to send it again."
        job("Looking on %s..." % SITE["name"], work)
    elif what in ("prepare", "cancel", "upload", "join"):
        if book.get("lost"):
            raise ValueError("I sent this book before and don't know yet if it arrived. Press Look again first.")
        if book.get("uploaded") or not can_upload():
            raise ValueError("This book can't be uploaded from here." if not can_upload() else "This book is already uploaded.")
        if what == "cancel":
            book["preview"] = None
        elif what == "prepare":
            def look():
                try:
                    prepare(book)
                except ValueError as ex:
                    book["upload_note"] = str(ex)
            job("Getting the cover...", look)
        elif what == "join":                                   # the person looked at the entry and wants theirs added to it
            j = (book.get("preview") or {}).get("join")
            if not j or q.get("number") != j["number"]:
                raise ValueError("Press Upload on the book first, so you can look it over.")

            def add():
                book["upload_note"] = ""
                del book["preview"]["join"]
                try:
                    upload_book(book, j["name"], j["picked"], j["number"])
                except ValueError as ex:
                    book["upload_note"] = str(ex)
            job("Getting ready...", add)
        else:
            if not book.get("preview") or q.get("ticked") != len(book["preview"]["ticks"]):
                raise ValueError("Tick every box first, so you know the book is right.")
            name, c = book["preview"]["name"] if book["preview"].get("fixed") else str(q.get("name") or "").strip(), book["preview"].get("choices")
            picked = [x for x in c["options"] if x in (q.get("picked") or [])] if c else []
            if c and (len(picked) < c["least"] or (c.get("one") and len(picked) != 1)):
                raise ValueError(c["text"])

            def work():
                book["upload_note"] = ""
                try:
                    upload_book(book, name, picked)
                except ValueError as ex:
                    book["upload_note"] = str(ex)
            job("Getting ready...", work)
    elif what == "make":
        job("Making files...", make_all)
    elif what == "open":
        os.makedirs(FINISHED, exist_ok=True)
        if os.name == "nt":
            os.startfile(FINISHED)
        else:
            try:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", FINISHED])
            except OSError:
                raise ValueError("I can't open folders here. Your files are in " + FINISHED)
    else:
        raise ValueError("Unknown request.")
    if what in ("pick", "ok", "edit") and not STATE["busy"]:   # the others save when their job is done
        keep_checked()
    return {}


class Page(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body, kind="application/json"):
        self.send_response(code)
        for k, v in (("Content-Type", kind + "; charset=utf-8"), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"), ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer")):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def play(self, path, kind):
        """Sends an audio file to the page, in the pieces the browser asks for."""
        try:
            with open(path, "rb") as fh:
                size = os.fstat(fh.fileno()).st_size
                m = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "")
                a, b = (int(m[1]), min(int(m[2] or size - 1), size - 1)) if m else (0, size - 1)
                if a > b:
                    return self.reply(416, b"{}")
                self.send_response(206 if m else 200)
                for k, v in [("Content-Type", kind), ("Content-Length", str(b - a + 1)), ("Accept-Ranges", "bytes"), ("Cache-Control", "no-store")] + ([("Content-Range", "bytes %d-%d/%d" % (a, b, size))] if m else []):
                    self.send_header(k, v)
                self.end_headers()
                fh.seek(a)
                left = b - a + 1
                while left > 0:
                    part = fh.read(min(262144, left))
                    if not part:
                        break
                    self.wfile.write(part)
                    left -= len(part)
        except OSError:                                        # the browser stops listening halfway all the time
            pass

    def local(self):                                           # only this computer's own browser, on this address
        return self.headers.get("Host") in ("127.0.0.1:%d" % self.server.server_port, "localhost:%d" % self.server.server_port)

    def do_GET(self):
        cover = COVERS.get(self.path[7:]) if self.path.startswith("/cover/") else None
        if cover and self.local():
            return self.reply(200, cover, "image/png" if cover[:1] == b"\x89" else "image/jpeg")
        if self.path.startswith("/play/") and self.path[6:] in PLAYS and self.local():
            return self.play(*PLAYS[self.path[6:]])
        book = STATE["books"].get(self.path[8:]) if self.path.startswith("/author/") else None
        if book and self.local():
            self.send_response(302)
            for k, v in (("Location", where_to_check(book)), ("Content-Length", "0"), ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer")):
                self.send_header(k, v)
            return self.end_headers()
        if not self.local() or self.path != "/":
            return self.reply(404, b"{}")
        with open(os.path.join(HERE, "page.html"), encoding="utf-8") as fh:
            self.reply(200, fh.read().replace("%%TOKEN%%", TOKEN).encode("utf-8"), "text/html")

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        if not self.local() or not secrets.compare_digest(self.headers.get("X-Token") or "", TOKEN) or size > 1_000_000:
            return self.reply(403, b'{"error": "Please close this page and start Book Upload Helper again."}')
        try:
            out = api(self.path.rsplit("/", 1)[-1], json.loads(self.rfile.read(size) or b"{}"))
        except (ValueError, OSError) as ex:
            out = {"error": str(ex)}
        self.reply(200, json.dumps(out).encode("utf-8"))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ThreadingHTTPServer.allow_reuse_address = os.name != "nt"      # on Windows two copies could otherwise share one address
    for port in range(8765, 8775):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), Page)
            break
        except OSError:
            continue
    else:
        sys.exit("I couldn't start. Close any other Book Upload Helper windows and try again.")
    url = "http://127.0.0.1:%d/" % port
    updated = update_ready()
    look = threading.Thread(target=look_for_newer, daemon=True)
    look.start()
    look.join(3)                                               # so the page can show it straight away, without waiting long when offline
    if os.name == "nt" and sys.stdout.isatty():
        os.system("")                                          # lets older windows show colours
        print("\033[48;2;24;78;60m\033[38;2;255;250;238m\033[2J\033[H", end="")      # the same green as the icon
    print("\n   BOOK UPLOAD HELPER\n   " + "=" * 18 + "\n\n   It's running. Leave this window open while you use it.\n   Close it when you're done.\n\n   The page didn't open by itself? Go to: " + url + "\n" + ("\n   Brought up to date: %s.\n" % ", ".join(updated) if updated else ""), flush=True)
    if "--no-browser" not in sys.argv and (sys.platform != "linux" or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
