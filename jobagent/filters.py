"""Rules that need no AI: place, language, age, salary, duplicates.

check(job) returns a reason to drop the job, or None to keep it. Uncertain cases are kept and flagged.
"""
import re
from datetime import date

from rapidfuzz import fuzz

from .models import norm

# Places -> country. Cities cover posts that name no country.
COUNTRIES = {
    "Germany": "germany|deutschland|berlin|munich|münchen|muenchen|hamburg|cologne|köln|koeln|frankfurt|stuttgart|düsseldorf|dusseldorf|duesseldorf|leipzig|dresden|hannover|hanover|nuremberg|nürnberg|bonn|karlsruhe|mannheim|heidelberg|bremen|essen|dortmund|münster|augsburg|potsdam|magdeburg|bielefeld|wiesbaden|aachen|freiburg|regensburg|mainz|homeoffice|bundesweit|de",
    "Netherlands": "netherlands|nederland|amsterdam|rotterdam|utrecht|eindhoven|the hague|den haag|nl",
    "Austria": "austria|österreich|vienna|wien|graz|linz|salzburg",
    "Spain": "spain|españa|madrid|barcelona|valencia|málaga|malaga|es",
    "France": "france|paris|lyon|toulouse|nantes|bordeaux|lille|fr",
    "Portugal": "portugal|lisbon|lisboa|porto|pt",
    "Italy": "italy|italia|milan|milano|rome|roma|turin",
    "Poland": "poland|polska|warsaw|warszawa|krakow|kraków|wroclaw|wrocław|gdansk|poznan|pl",
    "Sweden": "sweden|sverige|stockholm|gothenburg|malmö|malmo|se",
    "Finland": "finland|helsinki|fi",
    "Belgium": "belgium|brussels|antwerp|ghent",
    "Luxembourg": "luxembourg",
    "Czechia": "czech|czechia|prague|praha|brno",
    "Hungary": "hungary|budapest", "Romania": "romania|bucharest|cluj", "Bulgaria": "bulgaria|sofia",
    "Greece": "greece|athens|thessaloniki", "Croatia": "croatia|zagreb", "Slovenia": "slovenia|ljubljana",
    "Slovakia": "slovakia|bratislava", "Estonia": "estonia|tallinn", "Latvia": "latvia|riga",
    "Lithuania": "lithuania|vilnius|kaunas", "Cyprus": "cyprus|limassol|nicosia", "Malta": "malta|sliema|valletta",
    "United Kingdom": "united kingdom|england|scotland|wales|great britain|london|manchester|edinburgh|bristol|leeds|cambridge|oxford|uk|gb|gbr",
    "Ireland": "ireland|dublin|cork|ie", "Denmark": "denmark|copenhagen|københavn|aarhus|dk",
    "Switzerland": "switzerland|schweiz|suisse|zurich|zürich|geneva|basel|bern|lausanne|zug|ch",
    "Norway": "norway|oslo|bergen",
}
PLACE_RX = {c: re.compile(rf"(?<![\w-])(?:{p})(?![\w-])", re.I) for c, p in COUNTRIES.items()}


def add_places(more):
    """Countries from config.yaml > places, for a search outside the ones above."""
    for country, words in (more or {}).items():
        PLACE_RX[country] = re.compile(rf"(?<![\w-])(?:{words})(?![\w-])", re.I)


EUROPE_RX = re.compile(r"\b(europe|european|emea|eu|europa|europaweit|dach|cet)\b", re.I)
SPONSOR_RX = re.compile(r"(visa sponsorship|sponsor(ship)? (is |are )?(available|offered|provided)|(offer|provide)s? (visa|relocation)[\w ,&/-]{0,30}(sponsorship|support)|we (can )?sponsor)", re.I)
NO_SPONSOR_RX = re.compile(r"(no|not|unable to|cannot|can't|don't|do not|without)[\w ,']{0,40}sponsor", re.I)

LEVEL = r"(?:b2|c1|c2|c1/c2|b2/c1)"
STRONG = r"(?:fluent|fluency|native|proficien\w+|excellent|business[- ]fluent|very good|strong|professional|full professional|advanced|mother tongue)"
STARK = r"(?:fließend\w*|verhandlungssicher\w*|sehr gut\w*|ausgezeichnet\w*|exzellent\w*|perfekt\w*|einwandfrei\w*|hervorragend\w*|muttersprach\w*|sicher\w*|stilsicher\w*|gute[nrs]?)"
GERMAN_MUST = [re.compile(p, re.I) for p in [
    rf"{STRONG}(?:\W+[\w/()-]+){{0,6}}?\W+german\b(?!\s*(?:market|speaking (?:market|countr)|compan|customer|office|law|ecommerce|e-commerce|website))",
    rf"\bgerman\b(?:\W+[\w/()-]+){{0,5}}?\W+(?:{STRONG}|{LEVEL})\b",
    rf"\b{LEVEL}\b(?:\W+[\w/()-]+){{0,4}}?\W+(?:german|deutsch\w*)\b",
    rf"{STARK}(?:\W+[\w/()-]+){{0,6}}?\W+deutsch\w*",
    rf"\bdeutsch\w*(?:\W+[\w/()-]+){{0,6}}?\W+(?:{STARK}|{LEVEL})",
    r"\b(?:german|deutsch)[- ]?(?:speaker|muttersprachler)\b",
]]
OPTIONAL = re.compile(r"(nice[- ]to[- ]have|is a plus|a plus|is an advantage|advantage(ous)?|bonus|beneficial|not (a )?(must|require)|not needed|no german|preferred|ideally|desirable|von vorteil|wünschenswert|optional|kein muss|plus point|would be great|(german|deutsch)\w* or (french|dutch|spanish|italian|another))", re.I)
GERMAN_WORDS = re.compile(r"\b(und|der|die|das|mit|für|wir|bei|deine|dich|ist|ein|eine|nicht|oder|auf|werden|unsere[nrs]?)\b", re.I)
ENGLISH_WORDS = re.compile(r"\b(and|the|with|for|we|you|your|is|a|an|or|on|our|will|to|of)\b", re.I)


def countries_in(text):
    return [c for c, rx in PLACE_RX.items() if rx.search(text or "")]


def place(job, me):
    """Set country and tier. Returns a drop reason or None. me: the candidate part of config.yaml."""
    home, city = me["home_country"], me["home_city"]
    found = countries_in(job.location)
    text = job.description
    if not found and (EUROPE_RX.search(job.location) or not job.location.strip() or re.fullmatch(r"\W*(fully )?remote\W*", job.location, re.I)):
        near = " ".join(re.findall(r"[^.\n]*\b(?:remote|based in|location|locations|office in)\b[^.\n]*", text, re.I)[:12])
        found = countries_in(near)
        if not found and (EUROPE_RX.search(job.location) or EUROPE_RX.search(near)):
            found = ["Europe"]
        if not found:
            job.country, job.tier = "Unknown", 4
            job.flags.append("Location unclear")
            return None
    if not found:
        return f"outside your countries: {job.location[:60]}"
    if home in found:
        job.country = home
        job.tier = 1 if job.remote or city and re.search(rf"\b{re.escape(city)}\b", job.location, re.I) else 2
        return None
    if job.remote and re.search(rf"remote[^.\n]{{0,60}}({re.escape(home)}|within (the )?(eu\b|europe)|across europe|in europe)|europaweit", job.title + "\n" + job.location + "\n" + text, re.I) or found == ["Europe"]:
        job.country, job.tier = found[0], 3
        job.flags.append(f"Remote in Europe: confirm {home} is allowed")
        return None
    allowed = [c for c in found if c not in me["needs_sponsorship_in"]]
    if allowed:
        job.country, job.tier = allowed[0], 4
        job.flags.append(me["permit_note"].replace("{country}", allowed[0]))
        return None
    job.country, job.tier = found[0], 5
    if SPONSOR_RX.search(text) and not NO_SPONSOR_RX.search(text):
        job.flags.append(f"{found[0]}: needs sponsorship, the post mentions it")
        return None
    return f"{found[0]} without sponsorship"


def german_required(text):
    """'yes', 'unclear' or 'no'. Looks at one sentence or bullet at a time."""
    unclear = False
    for part in re.split(r"[\n;•]|(?<=[.!?])\s+", text or ""):
        if not re.search(r"german\b|deutsch", part, re.I):
            continue
        if any(rx.search(part) for rx in GERMAN_MUST):
            if not OPTIONAL.search(part):
                return "yes"
        elif re.search(r"(german|deutsch\w*)[\w ]{0,15}(skills|language|speak|kenntnis|knowledge)|\bB1\b|in (german|deutsch) (and|und)", part, re.I) and not OPTIONAL.search(part):
            unclear = True
    if unclear:
        return "unclear"
    if len(GERMAN_WORDS.findall(text or "")) > 1.5 * len(ENGLISH_WORDS.findall(text or "")):
        return "unclear"   # whole post is in German but states no level
    return "no"


OTHER_LANG = re.compile(r"\b(?:fluent|native|proficient|c1|c2)\b[^.\n;]{0,40}\b(french|dutch|spanish|italian|polish|swedish|danish|finnish|norwegian|czech|portuguese|hungarian|greek|romanian)\b", re.I)


def salary_max_eur(text):
    """Highest yearly euro amount in an employer's salary text, or None if unsure."""
    if not text or not re.search(r"€|eur", text, re.I) or re.search(r"month|hour|monat|stunde|/\s*(mo|h)\b", text, re.I):
        return None
    values = []
    for number, k in re.findall(r"(\d{1,3}(?:[.,  ]\d{3})+|\d{2,6})(?:[.,]\d{1,2})?\s*(k)?\b", text, re.I):
        v = int(re.sub(r"\D", "", number)) * (1000 if k else 1)
        if 20000 <= v <= 400000:
            values.append(v)
    return max(values) if values else None


SALARY_RX = re.compile(r"[^\n.]{0,40}(?:(?:€|EUR)\s?\d{2,3}(?:[.,]?\d{3}|\s?k)[^\n]{0,60}|\d{2,3}(?:[.,]\d{3}|\s?k)\s?(?:€|EUR|Euro)[^\n]{0,40})", re.I)
NOT_PAY = re.compile(r"million|mio|revenue|umsatz|budget|funding|funded|turnover|customers|fee|referral|raised|learning|development|bonus of|weiterbildung|investment", re.I)


def find_salary(job):
    if job.salary:
        return job.salary
    for m in SALARY_RX.finditer(job.description):
        line = m[0].strip()
        if not NOT_PAY.search(line) and salary_max_eur(line):
            return re.sub(r"\s+", " ", line).strip(" -•:")
    return ""


def reasons(job, cfg, today=None):
    """Every reason against a job, one at a time. Also fills in country, tier, salary and flags on the way."""
    today = today or date.today()
    f, me = cfg["filters"], cfg["candidate"]
    speaks = {l.lower() for l in me["languages"]}
    job.profile = cfg.profile_for(job.title) or ""
    if not job.profile:
        yield "title"
    if norm(job.company) in {norm(c) for c in f["exclude_companies"]}:
        yield "excluded company"
    reason = place(job, me)
    if reason:
        yield reason
    if job.posted:
        age = (today - date.fromisoformat(job.posted)).days
        if age > f["max_age_days"]:
            yield f"posted {age} days ago"
        elif age > 60:
            job.flags.append(f"Posted {age} days ago")
    german = "no" if "german" in speaks else german_required(job.title + "\n" + job.description)
    if german == "yes":
        yield "fluent German required"
    if german == "unclear":
        job.flags.append("German requirement unclear")
    other = OTHER_LANG.search(job.description)
    if other and other[1].lower() not in speaks and not re.search(r"\b(or|plus|bonus|advantage|nice)\b", job.description[max(0, other.start() - 60):other.end() + 60], re.I):
        job.flags.append(f"May need {other[1].title()}")
    job.salary = find_salary(job)
    top = salary_max_eur(job.salary)
    if top and top < f["min_salary_eur"]:
        yield f"salary below minimum ({job.salary[:60]})"


def check(job, cfg, today=None):
    """The first reason to drop a job the app found, or None to keep it."""
    return next(reasons(job, cfg, today), None)


def notes_only(job, cfg):
    """For links you add: nothing is dropped, every reason becomes a line in Gaps."""
    against = [{"title": "Title is outside your usual roles"}.get(r, r[0].upper() + r[1:]) for r in reasons(job, cfg)]
    job.flags = against + job.flags
    if not job.profile:                                     # still needs one of the two resumes to be scored against
        text = f"{job.title}\n{job.description}"            # the one whose words appear most often in the post
        job.profile = max(cfg.titles, key=lambda p: (bool(cfg.titles[p].search(job.title)), len(cfg.titles[p].findall(text))))
    return job


def same_job(a, b):
    """Same employer and nearly the same title. Different cities of one opening count as one job."""
    ca, cb = norm(a.company), norm(b.company)
    if not (ca == cb or ca.replace(" ", "") == cb.replace(" ", "") or (min(len(ca), len(cb)) > 4 and (ca.startswith(cb) or cb.startswith(ca)))):
        return False
    return fuzz.token_sort_ratio(norm(a.title), norm(b.title)) >= 92


def dedupe(jobs):
    """Keep the best copy: best location tier first, then an English version, then employer feeds over aggregators, then the longest text."""
    kept = []
    for job in sorted(jobs, key=lambda j: (j.tier, "German requirement unclear" in j.flags, j.source == "arbeitnow", -len(j.description))):
        if not any(same_job(job, k) for k in kept):
            kept.append(job)
    return kept


def already_applied(job, applied):
    """applied: list of (company, role) from the old tracker."""
    for company, role in applied:
        if norm(company) and norm(company) == norm(job.company) and fuzz.token_set_ratio(norm(role), norm(job.title)) >= 85:
            return True
    return False
