"""Find how each restaurant in ordinary.json takes bookings, by reading the restaurant's own website.

Reads the home page, and one reservations page if the home page has no booking link. Obeys robots.txt.
It never opens Resy, OpenTable, Tock or SevenRooms. It only notes links to them.
Writes booking.json: {"updated": date, "places": {"name|address": [site, link]}}. An empty link means
the site was found but not which page belongs to this location.
"""
import collections, concurrent.futures, datetime, html, json, re, socket, sys, unicodedata, urllib.error, urllib.parse, urllib.request, urllib.robotparser

AGENT = "RestaurantLinkFinder/1.0 (reads one or two pages a week)"
SIZE = 1_500_000
SLUG = r"([a-z0-9][a-z0-9-]{2,90})"
PATTERNS = [
    ("OpenTable", rf"opentable\.com/r/{SLUG}", "https://www.opentable.com/r/{}"),
    ("OpenTable", r"opentable\.com/restaurant/profile/(\d{2,8})", "https://www.opentable.com/restaurant/profile/{}"),
    ("OpenTable", r"opentable\.com/[^\s\"'<>]{0,200}?[?&]r(?:estaurant)?(?:id|ef)=(\d{2,8})", "https://www.opentable.com/restaurant/profile/{}"),
    ("OpenTable", rf"opentable\.com/{SLUG}(?=[\"'?\s\\])", "https://www.opentable.com/{}"),
    ("Resy", rf"resy\.com/cities/(?:ny|new-york-ny)/(?:venues/)?{SLUG}", "https://resy.com/cities/new-york-ny/venues/{}"),
    ("Tock", rf"exploretock\.com/{SLUG}", "https://www.exploretock.com/{}"),
    ("SevenRooms", rf"sevenrooms\.com/(?:reservations|explore)/{SLUG}", "https://www.sevenrooms.com/reservations/{}"),
]
MENTIONS = [("OpenTable", "opentable.com/"), ("Resy", "widgets.resy.com"), ("Resy", "resy.com/cities/"), ("Tock", "exploretock.com/"), ("SevenRooms", "sevenrooms.com/")]
NOT_SLUGS = {"widget", "start", "restaurant", "about", "blog", "legal", "single", "landmark", "tock.js", "tock", "info", "private-dining", "gift-cards", "my", "help", "features", "maps", "home", "booking", "restref", "terms", "privacy", "join"}


def flat(s):
    s = unicodedata.normalize("NFKD", s.lower().replace("&", "and")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", s).removeprefix("the")


def get(url):
    request = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "text/html"})
    with urllib.request.urlopen(request, timeout=12) as reply:
        if "html" not in reply.headers.get("Content-Type", "html"):
            return "", url
        return reply.read(SIZE).decode("utf-8", "replace"), reply.geturl()


def allowed(url):
    robots = urllib.robotparser.RobotFileParser()
    try:
        request = urllib.request.Request(urllib.parse.urljoin(url, "/robots.txt"), headers={"User-Agent": AGENT})
        with urllib.request.urlopen(request, timeout=8) as reply:
            text = reply.read(200_000).decode("utf-8", "replace")
        robots.parse(text.splitlines())
    except urllib.error.HTTPError as error:
        if error.code in (401, 403, 429):
            return lambda u: False
        return lambda u: True
    return lambda u: robots.can_fetch(AGENT, u)


def links(text):
    """Every booking link on a page, as {(site, link): slug}, and the booking sites it mentions."""
    text = urllib.parse.unquote(html.unescape(text)).replace("\\/", "/").replace("\\u002F", "/")
    found = {}
    for site, pattern, shape in PATTERNS:
        for slug in re.findall(pattern, text, re.I):
            slug = slug.lower().strip("-")
            if slug not in NOT_SLUGS:
                found[(site, shape.format(slug))] = slug
    return found, {site for site, mark in MENTIONS if mark in text.lower()}


def look(url):
    if urllib.parse.urlparse(url).netloc.removeprefix("www.") in ("opentable.com", "resy.com", "exploretock.com", "sevenrooms.com"):
        return links(url + " ")
    may = allowed(url)
    if not may(url):
        return {}, set()
    text, here = get(url)
    found, sites = links(text)
    if not sites:
        host = urllib.parse.urlparse(here).netloc
        for address in re.findall(r"href=[\"']([^\"'#]+)", text):
            page = urllib.parse.urljoin(here, html.unescape(address))
            if re.search(r"reserv|book-?a?-?table", page, re.I) and urllib.parse.urlparse(page).netloc == host and page != here and may(page):
                found, sites = links(get(page)[0])
                break
    return found, sites


def belongs(name, slug):
    """Whether a booking page's address names this restaurant, by whole words: "antoya" isn't "Anto"."""
    key, words = flat(name), [w for w in slug.split("-") if w]
    runs = {flat("".join(words[a:b])) for a in range(len(words)) for b in range(a + 1, len(words) + 1)}
    whole = flat(re.sub(r"-(new-york.*|nyc?|reservations.*|brooklyn)$", "", slug))
    if re.fullmatch(re.escape(key) + r"(ny|nyc|newyork|brooklyn|soho|westvillage)", flat(slug)):
        return True
    return key in runs or (len(whole) > 4 and key.startswith(whole))


def tidy(places):
    """Drops a page that doesn't name the place, or that several addresses share, since it may be another branch's."""
    shared = collections.defaultdict(set)
    for key, (site, page) in places.items():
        shared[page].add(key.split("|")[-1])
    for key, (site, page) in places.items():
        slug = page.rsplit("/", 1)[-1]
        if page and (len(shared[page]) > 1 or not (slug.isdigit() or belongs(key.split("|")[0], slug))):
            places[key] = [site, ""]
    return places


def choose(name, found, sites, alone):
    """The booking site and page for one restaurant. The page is left out unless it clearly belongs to it."""
    key = flat(name)
    match = [(s, l) for (s, l), slug in found.items() if not slug.isdigit() and belongs(name, slug)]
    # "wollenskys-grill" also contains part of its neighbour's name: prefer the closest length
    match.sort(key=lambda m: abs(len(flat(found[m])) - len(key)))
    near = [m for m in match if len(flat(found[m])) == len(flat(found[match[0]]))] if match else []
    if len(match) == 1 or (near and len(near) == 1 and not alone):
        return list(match[0])
    if match:
        kinds = {s for s, _ in match}
        return [kinds.pop(), ""] if len(kinds) == 1 else None
    numbers = [m for m, slug in found.items() if slug.isdigit()]
    if alone and len(found) == 1 and numbers:
        return list(numbers[0])
    return [next(iter(sites)), ""] if len(sites) == 1 else None


def main():
    socket.setdefaulttimeout(12)
    rows = [r for r in json.load(open("ordinary.json")) if r[6]]
    try:
        before = json.load(open("booking.json"))["places"]
    except FileNotFoundError:
        before = {}
    by_url = collections.defaultdict(list)
    for row in rows:
        by_url[row[6]].append(row)
    after, tally = {}, collections.Counter()
    with concurrent.futures.ThreadPoolExecutor(32) as pool:
        jobs = {pool.submit(look, url): url for url in by_url}
        for job in concurrent.futures.as_completed(jobs):
            group = by_url[jobs[job]]
            try:
                found, sites = job.result()
            except Exception as error:   # a site that is down keeps what was known about it
                tally["could not open: " + type(error).__name__] += 1
                for row in group:
                    key = f"{row[0]}|{row[2]}"
                    if key in before:
                        after[key] = before[key]
                continue
            tally["opened"] += 1
            for row in group:
                pick = choose(row[0], found, sites, len(group) == 1)
                if pick:
                    after[f"{row[0]}|{row[2]}"] = pick
                    tally[pick[0] + (" page" if pick[1] else " only")] += 1
    after = tidy(after)
    print(len(rows), "places,", len(by_url), "websites,", len(after), "with a booking site")
    for what, count in tally.most_common():
        print(count, what)
    if len(after) < len(before) * 0.7:
        sys.exit("Far fewer than last time, so the old list stays.")
    if after != before:
        with open("booking.json", "w") as out:
            json.dump({"updated": datetime.date.today().isoformat(), "places": dict(sorted(after.items()))}, out, ensure_ascii=False, indent=0)


if __name__ == "__main__":
    main()
