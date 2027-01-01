"""Rule-based reading of a headline (plus lead text) into a casualty claim. Pure functions, no network."""
import re
from datetime import date, timedelta
from functools import lru_cache

import yaml

from .common import ROOT, config, pkt_date

# ---------------------------------------------------------------- text cleanup

_WORDS = ("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
          "sixteen seventeen eighteen nineteen twenty").split()
_NUMWORDS = {w: i + 1 for i, w in enumerate(_WORDS)}
_NUMWORDS.update({f"{t}-{u}": base + i + 1 for t, base in (("twenty", 20), ("thirty", 30))
                  for i, u in enumerate(_WORDS[:9])})
_NUMWORDS.update({"thirty": 30, "forty": 40, "fifty": 50})
_NUMWORD_RE = re.compile(r"\b(%s)\b" % "|".join(sorted(_NUMWORDS, key=len, reverse=True)), re.I)
_MONTHS = "january february march april may june july august september october november december".split()
_MON = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?"
        r"|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)")
_DATE_RE = re.compile(rf"\b(?:({_MON})\.? (\d{{1,2}})(?:st|nd|rd|th)?\b|(\d{{1,2}})(?:st|nd|rd|th)? ({_MON})\b)")
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def clean(text):
    text = (text or "").translate(str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": " - "}))
    text = re.sub(r"\([^()]{0,60}\)", " ", text)
    return " ".join(text.split())


def _numbers(text):
    """Turn number words into digits and drop calendar dates so they are not read as counts."""
    text = _DATE_RE.sub(" DATE ", text)
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text)
    return _NUMWORD_RE.sub(lambda m: str(_NUMWORDS[m.group(1).lower()]), text)


def sentences(text):
    text = clean(text)
    text = re.sub(r"\b(Lt|Gen|Col|Maj|Capt|Brig|Dr|Mr|Ms|St|No|Dec|Nov|Jan)\.", r"\1", text)
    return [s.strip() for s in re.split(r"(?<=[.!?])[\"']? +(?=[A-Z\"'0-9])", text) if s.strip()]


# ---------------------------------------------------------------- vocabulary

NUM = r"\d{1,3}"
_QUAL = (r"(?:(?i:pakistani?|army|military|police|paramilitary|security(?: forces?'?)?|FC|frontier corps|frontier "
         r"constabulary|levies|rangers|CTD|ANF|anti-narcotics force|anti-narcotics|pak|KP|K-P|punjab|sindh|balochistan|counter-?terrorism|intelligence|elite force|traffic|railway|law[- ]enforcement|coast guards?|khasadar|"
         r"local|brave|other|off-duty|young|senior|army's|head)[ -])")
_RANK = (r"(?:constables?|majors?|captains?|colonels?|lieutenants?|sepoys?|havildars?|naiks?|subedars?|"
         r"DSPs?|SHOs?|ASIs?|SIs?|SPs?|sub-inspectors?|inspectors?)")
_NOUN = (r"(?:soldiers?|troops|troopers?|cops?|policem[ae]n|policewoman|policewomen|police ?personnel|"
         r"securitym[ae]n|servicem[ae]n|jawans?|" + _RANK + r"|"
         r"(?<=security )(?:personnel|officials?|m[ae]n)|(?<=forces )personnel|(?<=police )(?:officials?|officers?|"
         r"m[ae]n|personnel)|(?<=army )(?:officers?|m[ae]n|personnel|officials?)|(?<=military )(?:officers?|personnel)|"
         r"(?<=FC )(?:m[ae]n|personnel|officials?)|(?<=Levies )(?:m[ae]n|personnel|officials?)|"
         r"(?<=Rangers )(?:m[ae]n|personnel|officials?)|(?<=Constabulary )(?:m[ae]n|personnel|officials?)|"
         r"(?<=Corps )(?:m[ae]n|personnel|officials?)|(?<=ANF )(?:personnel|officials?)|(?<=narcotics )(?:personnel|officials?|officers?)|(?<=Guard )(?:personnel|officials?)|(?<=Guards )(?:personnel|officials?)|(?<=CTD )(?:personnel|officials?)|(?<=enforcement )(?:personnel|officials?)|"
         r"(?<=Pakistani )personnel|(?<=police )drivers?|levies(?:man|men)|police|personnel|rangers)")
_MENTION = re.compile(
    rf"(?:\b(?P<num>{NUM}|a|an|another)\s+(?P<more>(?:more|other|additional)\s+)?)?(?P<qual>{_QUAL}*)(?<![\w-])"
    rf"(?P<noun>(?i:{_NOUN}))(?![\w-])(?!'s)")

_ENEMY = (r"(?:militants?|terrorists?|insurgents?|fighters?|attackers?|gunm[ae]n|suspects?|bandits?|dacoits?|"
          r"robbers?|rebels?|Taliban|criminals?|outlaws?|commanders?)")
_OTHER = (r"(?:civilians?|others?|persons?|people|passers?-?by|son|brothers?|father|wife|daughter|driver|wom[ae]n|"
          r"child(?:ren)?|m[ae]n|labourers?|bystanders?|locals?|residents?|" + _ENEMY[3:-1] + r")")
_FOREIGN = re.compile(r"\b(Afghan|Indian|Taliban|Israeli|Iranian|American|US|U\.S\.|British|Russian|Ukrainian|Chinese|"
                      r"Turkish|Syrian|Iraqi|Lebanese|Yemeni|Saudi|Sudanese|Somali|Nigerian|Thai|Cambodian|Congolese|"
                      r"Myanmar|French|German|Polish|Korean|Malian|Nigerien|Kenyan|Egyptian|Colombian|Mexican|"
                      r"Philippine|Filipino|Australian|Canadian|Indonesian|Bangladeshi|Nepali|IDF|BSF|Hamas|Israel|India's|Afghanistan's)('s)?[ -]")

# words that may follow "X killed" when X is the victim (otherwise X is the one doing the killing)
_AFTER = (r"(?:in|as|during|at|when|after|by|while|and|on|near|outside|inside|along|following|responding|defending|"
          r"fighting|confronting|battling|combating|tackling|chasing|amid|last|this|yesterday|today|overnight|from|with|here|there|due|over|near|whilst|close|across|"
          r"protecting|guarding|of|to|are|were|was|is|monday|tuesday|wednesday|thursday|friday|saturday|sunday|DATE)")
_PASSIVE = (r"(?:(?:were|was|are|is|have been|has been|had been|also|reportedly|been|got|later)\s+){0,3}"
            r"(?:(?:martyred|killed|shot dead|shot and killed|gunned down|slain)"
            rf"(?!\s+(?!{_AFTER}\b|{NUM}\s+(?:others?\s+)?(?:injured|wounded|hurt)\b)(?i:[a-z0-9]))"
            r"|dead\b|dies?\b|died\b|succumbs?\b|succumbed\b"
            r"|embraced? (?:martyrdom|shahadat)|embraces (?:martyrdom|shahadat)|attain(?:s|ed)? martyrdom"
            r"|(?:lost|loses?|laid down) (?:his|her|their) (?:life|lives))")
_NONSEC_ITEM = rf"(?:{NUM}|a|an|his|another)?\s*(?:[a-z-]+\s+){{0,2}}?{_OTHER}\b"
_CONNECT = re.compile(
    r"(?P<names>(?:\s+(?!(?i:killed|martyred|shot|dead|die[sd]?|dying|succumb(?:s|ed)?|lose[sd]?|lost|laid|among|including|attack|assault|blast|operation|injured|wounded|embraces?d?)\b)[A-Z][a-z]+){0,3})"
    r"(?P<doing>\s+(?:woman\b|(?:guarding|escorting|protecting) (?:[\w'-]+ ){0,3}?(?:team|workers?|vaccinators?|convoy|post)))?"
    r"(?P<of>\s+of (?:the )?(?:[A-Z][\w-]*\s?){1,4})?"
    r"(?P<incl>,?\s+including [^,.;]{1,60}?(?:,|(?=\s+(?:were |was |have been )?(?:martyred|killed|shot|dead|died|lost|embraced))))?"
    rf"(?P<items>(?i:(?:\s*(?:,|and|&|as well as|along with)\s*{_NONSEC_ITEM},?)*))"
    r"\s*")
_ACTIVE = re.compile(
    r"\b(?P<verb>(?i:kill(?:s|ed|ing)?|martyr(?:s|ed|ing)?|shoots? dead|shot dead|gun(?:s|ned)? down|"
    r"claim(?:s|ed)? (?:the )?(?:life|lives) of|martyrdom of|deaths? of|killing of))\s+(?:at least\s+|over\s+)?"
    rf"(?i:(?:{NUM} (?:civilians|people|persons|labourers)(?:,| and) (?:a |an )?)?)\Z")
# the same, with militants killed listed first: "operations kill 45 militants and 23 soldiers"
_ACTIVE_BOTH = re.compile(r"\b(?P<verb>(?i:kill(?:s|ed|ing)?))\s+(?:at least\s+|over\s+)?"
                          rf"{NUM}\s+(?:[\w'-]+\s+){{0,2}}?(?i:militants|terrorists|insurgents|fighters|attackers)\s*(?:,|and|,\s*and)\s*\Z")
_RISES = re.compile(r"(?:toll|number)\b(?P<mid>[^.;]{0,60}?)\b(?:rises?|rose|risen|climbs?|climbed|mounts?|mounted|"
                    rf"increases?|increased|reaches|reached|jumps?|jumped) to (?P<n>{NUM})\b", re.I)

_BRANCH = [("police", r"polic|cop|constable|CTD|DSP|SHO\b|ASI|\bSIs?\b|\bSPs?\b|inspector|elite force"),
           ("paramilitary", r"\bFC\b|frontier|levies|rangers|coast guard|khasadar|paramilitary|\bANF\b|narcotics"),
           ("military", r"soldier|troop|army|military|major|captain|colonel|lieutenant|sepoy|havildar|naik|subedar|"
                        r"jawan|servicem")]


def _branch(phrase):
    for name, rx in _BRANCH:
        if re.search(rx, phrase, re.I):
            return name
    return "unspecified"


def combine_branches(branches):
    branches = set(branches) - {None}
    if len(branches) > 1:
        branches.discard("unspecified")
    return branches.pop() if len(branches) == 1 else "unspecified"


# ---------------------------------------------------------------- casualty mentions

class Found:
    def __init__(self):
        self.count = 0
        self.branches = []
        self.vague = None   # reason when deaths are mentioned but cannot be counted


def _count(m):
    num, noun = m["num"], m["noun"].lower()
    if num and num.isdigit():
        return int(num)
    if num:                                  # a / an / another
        return 1
    singular = not noun.endswith(("s", "men")) or noun in ("policeman", "policewoman")
    if noun in ("police", "personnel", "police personnel", "policepersonnel", "troops"):
        return None
    if noun.endswith(("man", "woman")):
        return 1
    return 1 if singular else None


def _foreign(text, start, qual):
    return bool(_FOREIGN.search(text[max(0, start - 30):start] + qual + " "))


_MEMBERS = re.compile(rf"\b({NUM}) (?:members|personnel|officers|officials|men) of (?:the )?(?:Pakistan(?:i|'s)? )?"
                      r"(security forces|police|army|military|paramilitary forces?|frontier corps|frontier constabulary|"
                      r"levies|rangers|FC)\b", re.I)
_SONS = re.compile(rf"\b({NUM}) (?:(?:brave|valiant|gallant) )?sons of (?:the )?(?:Pak(?:istan)? )?(army|police)\b", re.I)
_POLICE_TARGET = re.compile(r"\bpolice (?:van|vehicle|mobile|station|post|check ?post|checkpoint|patrol|convoy)\b", re.I)


def _reword(text):
    """Put indirect ways of naming the dead into the "<number> <force> personnel" form."""
    text = _MEMBERS.sub(lambda m: f"{m[1]} {m[2].lower()} personnel", text)
    text = _SONS.sub(lambda m: f"{m[1]} {m[2].lower()} personnel", text)
    if _POLICE_TARGET.search(text):  # "gunmen ambush police van, 5 officers dead"
        text = re.sub(rf"\b({NUM}) (officers?)\b", r"\1 police \2", text, flags=re.I)
    return text


def scan(sentence):
    """Security-force deaths stated in one sentence."""
    text = _reword(_numbers(clean(sentence)))
    found = Found()
    consumed = -1
    pending = []                             # security items waiting for a shared verb ("Major, soldier killed")
    mentions = list(_MENTION.finditer(text))
    for i, m in enumerate(mentions):
        if m.start() < consumed:
            continue
        before, after = text[:m.start()], text[m.end():]
        if _foreign(text, m.start(), m["qual"]):
            pending = []
            continue
        if re.search(r"\b(?:killers?|murderers?|suspects?|accused|kin|family|families|heirs|widow|son|funeral prayers?) of "
                     r"(?:the |a )?$", before, re.I) and not (re.search(r"funeral", before, re.I) or (
                    _FUNERAL.search(text) and re.match(r"\s+(?:killed|martyred)\b", after, re.I))):
            continue
        n, phrase = _count(m), (m["qual"] + m["noun"])
        hit = False
        # "5 killed, including 2 soldiers" / "2 soldiers among 5 killed" / "Major among 5 martyred"
        among = re.match(rf"\s+(?:[A-Z][a-z]+\s+){{0,2}}among (?:the )?(?:(?P<total>{NUM})\s+)?(?:[a-z]+\s+){{0,2}}?"
                         r"(?P<verb>killed|martyred|dead|died|injured)", after)
        incl = re.search(r"\b(?i:killed|dead|died|martyred)\b[^.;:]{0,50}?\b(?:including|among them|among whom)\s+(?:(?:a|an|the)\s+)?$", before, re.I)
        if among and among["verb"] != "injured":
            hit = True
            if m["num"] is None and n == 1 and among["verb"] == "martyred" and among["total"]:
                n = None if int(among["total"]) > 1 else 1
        elif (re.search(rf"\b{NUM}(?:\s+(?:people|persons|others))?\s*,?\s*including\s+$", before)
              and re.match(rf"(?i)(?:\s*(?:,|and)\s*{_NONSEC_ITEM})*\s*,\s*(?:(?:were|was|are)\s+)?(?:killed|dead|died|martyred)\b",
                           after)):
            hit = True
        elif incl and not re.match(r"\s+(?:were |was )?(?:injured|wounded)", after):
            hit = True
        # "... 2 soldiers" after an active verb: "militants kill 2 soldiers"
        active = _ACTIVE.search(before)
        if not active and m["num"] and not re.match(r"\s*(?:arrest|captur|recover|detain)", after):
            active = _ACTIVE_BOTH.search(before)
        if active and not re.match(r"\s*(?:said|says?|sources|spokes|claim|officials? said|(?:were |was )?(?:injured|wounded)|"
                                   r"in (?:an? )?(?:operation|encounter) )", after):
            bare_collective = m["num"] is None and n is None and m["noun"].lower() in ("police", "troops", "personnel")
            involved = re.search(r"\b(?:involved in|wanted (?:for|in)|accused of|suspected of|for) (?:the )?$",
                                 before[:active.start()], re.I)
            if not bare_collective and not involved:
                hit = True
        # passive: "2 soldiers(, 5 militants) were killed"
        c = _CONNECT.match(after)
        rest = after[c.end():]
        if c["names"] and not re.fullmatch(r"(?i)" + _RANK, m["noun"]):
            rest = after[c.end():] if m["noun"].lower().startswith("police") else "x " + rest
        verb = re.match(_PASSIVE, rest, re.I)
        if verb:
            if re.match(r"\s*or (?:injured|wounded)", rest[verb.end():], re.I):
                found.vague = "figure mixes killed and wounded"
                pending = []
                continue
            hit = True
        elif re.match(r"killed or (?:injured|wounded)", rest, re.I):
            found.vague = "figure mixes killed and wounded"
        if not hit:
            nxt = mentions[i + 1] if i + 1 < len(mentions) else None
            gap = text[m.end():nxt.start()] if nxt else None
            if gap is not None and re.fullmatch(r"(?:\s+[A-Z][a-z]+){0,3}\s*(?:,|and|&|,\s*and|as well as|along with)\s*", gap):
                pending.append((n, phrase))
            else:
                pending = []
            continue
        if m["more"] and m["num"] and m["num"].isdigit():
            found.vague = "additional deaths without a new total"
            pending = []
            continue
        items = pending + [(n, phrase)]
        pending = []
        if any(k is None for k, _ in items):
            found.vague = "number of security personnel killed is not stated"
            continue
        found.count += sum(k for k, _ in items)
        found.branches += [_branch(p) for _, p in items]
        consumed = m.end() + (c.end("incl") if c["incl"] else 0)
    rises = _RISES.search(text)
    if rises and not re.search(r"bringing|taking", text[max(0, rises.start() - 40):rises.start()], re.I):
        security = _MENTION.search(rises["mid"]) or re.search(
            r"(?:soldiers?'?|troops'?|martyred|security (?:personnel|forces)'?|police(?:men)?'?)[ -](?:death )?$",
            text[:rises.start()], re.I)
        if security and not _FOREIGN.search(text[:rises.start()][-40:]):
            found.count = int(rises["n"])
            found.branches = found.branches or [_branch(rises["mid"] + text[:rises.start()][-30:])]
            found.vague = None
    if not found.count and not found.vague:
        found.vague = _vague(text)
    return found


def _vague(text):
    if not _MENTION.search(text) and not re.search(r"\bpolice\b|security forces", text, re.I):
        return None
    if re.search(rf"\b(?:{NUM}|several|many|dozens)\s+(?:{_OTHER[3:-1]})\b[^,;:]{{0,12}}?\b(?:killed|dead|martyred)", text) \
            and not re.search(rf"\b(?:{NUM}|several|many)\s+(?:people|persons|others)\b", text, re.I):
        return None
    bare = re.search(rf"(?:\b{NUM}|^{NUM})\s+(?:(?:people|persons|others)\s+)?(?:were |was )?(?:killed|dead|martyred|die)\b",
                     text, re.I)
    if bare and re.search(r"polic|cop\b|soldier|troop|security|army|FC\b|levies|rangers|personnel", text, re.I):
        return "deaths reported near security forces, but the victims are not identified"
    if re.search(r"\b(?:soldiers|cops|policemen|troops|personnel|constables)\b[^.,;]{0,20}?\b(?:martyred|killed)"
                 rf"(?!\s+(?!{_AFTER}\b)[a-z0-9])", text, re.I) and not _FOREIGN.search(text):
        return "number of security personnel killed is not stated"
    return None


# ---------------------------------------------------------------- place and date

@lru_cache
def _gazetteer():
    data = yaml.safe_load((ROOT / "gazetteer.yaml").read_text(encoding="utf-8"))
    districts, provinces = [], []
    for province, spec in data.items():
        provinces += [(a, province) for a in spec["aliases"]]
        for district, aliases in spec["districts"].items():
            districts += [(a, district, province) for a in [district, *aliases]]
    alt = lambda names: re.compile(r"(?<![\w.])(%s)(?![\w])" % "|".join(
        re.escape(n) for n in sorted(names, key=len, reverse=True)))
    return (alt(a for a, _, _ in districts), {a: (d, p) for a, d, p in districts},
            alt(a for a, _ in provinces), dict(provinces))


def places(text):
    """(districts found as {(district, province)}, provinces found)."""
    d_re, d_map, p_re, p_map = _gazetteer()
    text = clean(text)
    text = re.sub(r"Khyber[- ]Pakhtunkhwa", "KP", text)
    # "... days after the Reko Diq attack" locates an earlier event, not this one
    text = re.sub(r"(?i)\b(?:days?|weeks?|hours) after [^,.;:]*", " ", text)
    # officials' titles are not locations
    text = re.sub(r"\b(?:Punjab|Sindh|Balochistan|KP) (?:Rangers|Regiment)\b", " ", text)
    # foreign outlets often give only a region
    text = re.sub(r"(?i)\b(?:north[- ]?west(?:ern)? Pakistan|Pakistan's (?:restive )?north[- ]?west)\b", " KP ", text)
    text = re.sub(r"(?i)\b(?:south[- ]?west(?:ern)? Pakistan|Pakistan's (?:restive )?south[- ]?west)\b",
                  " Balochistan ", text)
    districts = {d_map[m.group(1)] for m in d_re.finditer(text)}
    provinces = {p_map[m.group(1)] for m in p_re.finditer(text)} | {p for _, p in districts}
    return districts, provinces


def event_date(text, published):
    """(date, basis): a weekday or calendar date in the text, resolved against publication in Pakistan time."""
    pub = pkt_date(published)
    text = clean(text)
    m = _DATE_RE.search(text)
    if m:
        month = next(i for i, n in enumerate(_MONTHS, 1) if n.startswith((m[1] or m[4]).lower()[:3]))
        try:
            found = date(pub.year, month, int(m[2] or m[3]))
            if found > pub + timedelta(days=1):
                found = found.replace(year=pub.year - 1)
            return found.isoformat(), "stated"
        except ValueError:
            pass
    m = re.search(r"\b(%s)\b" % "|".join(w.title() for w in _WEEKDAYS), text)
    if m:
        back = (pub.weekday() - _WEEKDAYS.index(m[1].lower())) % 7
        return (pub - timedelta(days=back)).isoformat(), "stated"
    if re.search(r"\byesterday\b", text, re.I):
        return (pub - timedelta(days=1)).isoformat(), "stated"
    return pub.isoformat(), "published"


# ---------------------------------------------------------------- article kind

_OPINION = re.compile(r"^(?:opinion|editorial|analysis|explainer|comment|op-ed|column)\b|fact[- ]?check|"
                      r"what happened|explained\b|^(?:why|how|what|who|can|is|are|will)\b|\?\s*$|\| *opinion|"
                      r"\binterview\b|\? ", re.I)
_RECAP = re.compile(
    r"\b(?:in|during|for) (?:january|february|march|april|may|june|july|august|september|october|november|december)\b(?! \d)|"
    r"\b(?:in|during|of) (?:19|20)\d\d\b|\b(?:this|last|past) (?:year|month)\b|\b(?:past|last) (?:\d+|few) "
    r"(?:days|weeks|months|years)\b|\bso far\b|\bsince (?:january|19\d\d|20\d\d)\b|\brecord\b|\bannual\b|\bmonthly\b|"
    r"\banniversary\b|\bremember(?:ed|ing)?\b|\b\d+ years? (?:ago|on|after|since)\b|martyrs'? day|\btimeline\b|"
    r"\ba look at\b|\byear in review\b|\bPICSS\b|\bCRSS\b|\bPIPS\b|think[- ]?tank|\bterror(?:ism)? (?:cases|incidents)\b|"
    r"\bin \d+ (?:attacks|incidents|operations)\b|\b20\d\d (?:saw|was|in review)\b|deadliest (?:year|month)", re.I)
_BACKGROUND = re.compile(r"\b(?:last (?:week|month|year)|earlier (?:this|last|in)|previously|in (?:a )?similar|"
                         r"(?:weeks?|months?|years?) ago|in (?:january|february|march|april|may|june|july|august|september|"
                         r"october|november)|since|this year|in 20\d\d|on the same day|meanwhile|a day (?:earlier|before))\b", re.I)
_GROUPS = (r"(?:BLA|BLF|BRG|TTP|Baloch(?:istan)? Liberation \w+|Baloch (?:militants?|separatists?|rebels?)|(?:Pakistani |Afghan )?"
           r"Taliban|Afghanistan|Kabul|Afghan (?:government|officials?|forces|(?:defence )?ministry)|India|militant group|"
           r"militants|separatists|ISKP|IS-K|Daesh|Islamic State)")
_CLAIM = re.compile(rf"\b{_GROUPS}(?:'s?)?(?: \w+)? (?:claims?|claimed|says?|said|announces?)\b(?! (?:responsibility|of))|"
                    rf"(?:,|:|\baccording to|\bsays|\bclaims?) {_GROUPS}\s*$|\bclaims? (?:to have |it |of )?kill|"
                    rf"^{_GROUPS}\b.{{0,90}}\bsays?\b|\bin \d+ (?:\w+ ){{0,2}}(?:BLA|BLF|TTP) attacks", re.I)
_ABROAD = re.compile(r"\b(?:Pakistan(?:i|'s)? (?:air[ -]?)?(?:strikes?|air ?raids?|jets|bombs|bombing|shelling)|"
                     r"(?:strikes?|air ?strikes?|attack|bomb\w*) (?:on|in|into|inside) Afghan|in Afghanistan's|Afghanistan's \w+ province)\b", re.I)
_ENEMY_STATE = re.compile(r"retaliat|\bAfghan(?:istan)?(?: forces?| troops)? (?:attacks?|strikes?|hits?|kills?)\b|"
                          r"\bfrom Afghanistan on Pakistan", re.I)
_ROLLUP = re.compile(r"\b(?:two|three|four|five|multiple|several|\d+) (?:\w+ )?(?:provinces|operations|clashes|attacks|"
                     r"incidents|encounters)\b|\bacross (?:\w+ )?districts\b|"
                     r"\bin (?:two|three|different|separate) districts\b|\bseparate (?:\w+ )?(?:attacks|clashes|incidents|operations|encounters|ambushes)\b",
                     re.I)
_NOT_DUTY = re.compile(r"\b(?:road (?:accident|mishap|crash)|traffic accident|car crash|collision|overturn|heart attack|"
                       r"cardiac|suicide(?! (?:bomb|attack|blast|bomber|vest|car))|kills? (?:him|her)self|drown|electrocut|"
                       r"colleague|accidental(?:ly)?|misfir|goes off|domestic|family (?:dispute|feud)|personal (?:enmity|dispute)|old enmity|"
                       r"avalanche|landslide|helicopter crash|plane crash)", re.I)
_RELATIVE = re.compile(
    r"\b(?:cop|policem[ae]n|constable|soldier|ASI|SHO|inspector|official|levies man)\b,? (?:and|along with|with) "
    r"(?:his |her )?(?:son|brother|father|wife|daughter|nephew|cousin|relative)\b", re.I)
_PRIVATE = re.compile(r"\b(?:enmity|dispute|feud|robbery|robbers?|dacoity|snatch\w*|mugg\w*)\b", re.I)
_DUTY = re.compile(r"militant|terror|attack|ambush|encounter|operation|raid|shootout|martyr|check ?post|patrol|\bduty\b|"
                   r"\bTTP\b|\bBLA\b|IED|blast", re.I)
_FUNERAL = re.compile(r"\bfuneral|laid to rest|\bburied\b|namaz-e-janaza|last rites|condol|\btributes?\b|pays? (?:homage|respects)|"
                      r"\bfamil(?:y|ies) of (?:the )?martyred|martyred [\w' ]{0,30}famil|visits? (?:the )?famil|compensation|\bmourns?\b", re.I)
_VICTIM = (r"(?:(?:police )?(?:constables?|cops?|policem[ae]n|police (?:officials?|officers?|personnel)|soldiers?|"
           r"ASI|SHO|DSP|inspector|FC (?:man|men|personnel)|levies (?:man|men|personnel)|rangers?))")
# "suspects in constable's killing ...", "killers of two policemen ...": the death is older than the story
_EARLIER = re.compile(rf"\b(?:suspects?|accused|killers?|murderers?|wanted|involved)\b(?:[^.;:,]{{0,30}}?\b(?:in|of|for))?"
                      rf"(?: (?:the )?(?:{NUM}|a|an)\b)?(?: the)?\s+{_VICTIM}(?:'s|s')?(?: (?:killing|murder)\b)?", re.I)


def _refers_back(title):
    """True if the only force death in the headline is an earlier one it refers to."""
    text = _numbers(title)
    refs = [m for m in _EARLIER.finditer(text) if re.search(r"(?:killing|murder)$", m[0], re.I)
            or re.search(r"\b(?:killers?|murderers?) of\b|\b(?:killing|murder)(?: of)? (?:the |a |an )?(?:\d+ )?" + _VICTIM,
                         text[:m.end()], re.I)]
    if not refs:
        return False
    rest = _EARLIER.sub(" the case ", text)
    rest = re.sub(rf"(?i)\b(?:killing|murder) of (?:the |a |an )?(?:\d+ )?{_VICTIM}", " the case", rest)
    return not scan(rest).count


_VIOLENT = re.compile(r"kill|dead|death|die[sd]?\b|martyr|attack|blast|bomb|ambush|clash|operation|funeral|laid to rest|"
                      r"terror|gunm[ae]n|militant|shot|IED|firing|encounter|raid|assault|toll", re.I)
_ABOUT_PK = re.compile(r"\bPakistan(?:i|'s)?\b|\bPak (?:soldiers?|troops|army|forces)\b|\bISPR\b|\bAzad Kashmir\b")
_ELSEWHERE = re.compile(r"\b(?:India|Indian|IIOJK|IOJK|Srinagar|Afghanistan|Afghan|Gaza|Israel|Iran|Iranian|Lebanon|Syria|Iraq|"
                        r"Yemen|Ukraine|Russia|Sudan|Somalia|Nigeria|Thailand|Myanmar|Congo|Mali|Niger|Colombia|Mexico|"
                        r"Turkey|Bangladesh|Nepal|Indonesia|Australia|Kashmir|Manipur|US|China)\b")


_LOCAL_WORDS = re.compile(r"martyr|shahadat|[Cc]onstable|terrorist|militant|checkpost|polio|across (?:\w+ )?districts|\bDera\b|\b(?:TTP|BLA|FC|Levies|Rangers|SHO|DSP|ASI|CTD|IED)\b")


def _about_pakistan(title, lead, publisher):
    text = f"{title} {lead}"
    if places(title)[1]:
        return True
    if _ELSEWHERE.search(title):
        return bool(_ABOUT_PK.search(title))
    if _ABOUT_PK.search(text) or places(lead)[1]:
        return True
    # an unlocated story in a Pakistani outlet must also use Pakistani wording ("Barnegat police officer" is not ours)
    return (publisher in config()["domestic_publishers"] and not _ELSEWHERE.search(lead)
            and bool(_LOCAL_WORDS.search(text)))


def _excerpt(chosen, limit=300):
    out = " ".join(dict.fromkeys(chosen))
    if len(out) <= limit:
        return out
    # keep the casualty words: trim the longest sentence around them
    m = re.search(r"martyr|killed|shot dead|gunned down|dead\b|lives?\b|succumb", out)
    start = max(0, (m.start() if m else 0) - limit + 120)
    if start:
        start = out.find(" ", start) + 1
    return out[start:start + limit].rsplit(" ", 1)[0]


def classify(title, body, published, publisher):
    """Return the claim dict for an article, or None if it reports no relevant deaths."""
    title = re.sub(r"\s+", " ", title or "").strip()
    ctitle = clean(title)
    lead = [s for s in sentences(body)[:5] if not _BACKGROUND.search(s)]
    if not _about_pakistan(ctitle, " ".join(lead[:3]), publisher):
        return None
    if _ABROAD.search(ctitle) and not _ENEMY_STATE.search(ctitle):
        return None
    head = scan(ctitle)
    body_hits = []
    if _VIOLENT.search(ctitle):
        body_hits = [(s, f) for s, f in ((s, scan(s)) for s in lead) if f.count or f.vague]
    counted = [(s, f) for s, f in body_hits if f.count]
    earlier = _refers_back(ctitle)
    if not (head.count or head.vague or body_hits or earlier):
        return None

    # which sentence supplies the figure: the headline, else the first counting body sentence
    figure = head if head.count else (counted[0][1] if counted else None)
    support = counted[0][0] if counted else (body_hits[0][0] if body_hits else "")
    context = [support] if support else []
    if not places(ctitle)[0]:
        context += [s for s in lead if places(s)[0]][:1]
    excerpt = _excerpt(context) if context else ""

    text = f"{ctitle}. {clean(support)}"
    districts, provinces = places(ctitle)
    if not districts:
        d2, p2 = places(excerpt)
        if len(provinces) <= 1:
            districts = {d for d in d2 if not provinces or d[1] in provinces}
            provinces = provinces or p2
    district = province = None
    if len(districts) == 1:
        district, province = next(iter(districts))
    elif len(provinces) == 1:
        province = next(iter(provinces))
    when, basis = event_date(f"{support} {ctitle}", published)
    branches = figure.branches if figure else head.branches
    claim = {"kind": "incident", "toll": figure.count if figure else None, "branch": combine_branches(branches),
             "district": district, "province": province, "date": when, "date_basis": basis,
             "funeral": bool(_FUNERAL.search(ctitle)), "excerpt": excerpt, "why": ""}

    def out(kind, why):
        claim.update(kind=kind, why=why)
        return claim

    if _OPINION.search(ctitle):
        return out("opinion", "opinion, explainer or fact-check")
    if _CLAIM.search(ctitle) or _ENEMY_STATE.search(ctitle) or (not head.count and _CLAIM.search(support)):
        return out("claim", "figure attributed to a militant group or foreign government")
    if earlier:
        claim["toll"] = None
        return out("ambiguous", "refers to an earlier killing")
    if _RECAP.search(ctitle) or (not head.count and _RECAP.search(support)):
        return out("recap", "historical, periodic or statistical round-up")
    if re.search(r"killed (?:or|and) (?:injured|wounded)|casualties", ctitle, re.I) and not head.count:
        return out("ambiguous", "figure mixes killed and wounded")
    if (_NOT_DUTY.search(text) or _RELATIVE.search(text)
            or (_PRIVATE.search(text) and not _DUTY.search(text))):
        return out("ambiguous", "death may not be in the line of duty")
    if not districts and re.search(r"\bDera\b(?! (?:Ismail|Ghazi|Bugti|Murad|Allah))", ctitle):
        return out("ambiguous", "the story does not say which Dera")
    if figure is None:
        return out("ambiguous", head.vague or (body_hits[0][1].vague if body_hits else None) or "unclear figure")
    if (not provinces and figure.count >= 10 and re.search(r"\boperations\b", ctitle, re.I)
            and re.search(rf"\b{NUM} (?:militants|terrorists|insurgents|fighters)\b|\bincluding {NUM}\b", _numbers(ctitle), re.I)):
        return out("rollup", "adds up more than one event")
    if len(provinces) > 1 or _ROLLUP.search(ctitle) or (not head.count and _ROLLUP.search(support)):
        return out("rollup", "adds up more than one event")
    if figure.count == 0 or figure.count > 100:
        return out("ambiguous", "implausible figure")
    return claim


_DEATH_WORD = re.compile(r"\b(?:kill(?:s|ed|ing)?|dead|deaths?|die[sd]?|dying|martyr\w*|shahadat|slain|shot|succumb\w*|"
                         r"(?:lost|lose|loses|laid down) \w+ (?:life|lives))\b", re.I)
_FORCE_WORD = re.compile(r"\b(?:soldiers?|troops?|troopers?|police\w*|cops?|constables?|security|army|military|"
                         r"paramilitary|forces?|personnel|FC|frontier|levies|rangers?|jawans?|major|captain|colonel|"
                         r"lieutenant|sepoy|CTD|ASI|SHO|DSP)\b", re.I)


def discard_reason(title, body, published, publisher):
    """Why an article that classify() rejected was left out, if its headline names a death and a force; else None."""
    title = clean(title)
    if not (_DEATH_WORD.search(title) and _FORCE_WORD.search(title)):
        return None
    lead = [s for s in sentences(body)[:5] if not _BACKGROUND.search(s)]
    if not _about_pakistan(title, " ".join(lead[:3]), publisher):
        return "The story does not appear to be about Pakistan."
    if _ABROAD.search(title) and not _ENEMY_STATE.search(title):
        return "It is about strikes or attacks outside Pakistan."
    return "No death of a member of Pakistan's security forces could be read from the headline or opening lines."
