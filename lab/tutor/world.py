"""What the tutor knows about this app and this student: every lab, every page, every typed reading.

An exam never leaks from here. Its circuits are named, its values are not.
"""

import re

from ..analytics import latest
from ..models import AssignmentProgress, Session, StudyNote
from . import course, evidence
from .circuits import CIRCUITS
from .studies import as_written

PAGES = {
    "prelab": "Questions to answer before building. Wrong answers get two hints, then the solution.",
    "study": "A guided session with the tutor: fix a mistake, watch the animated lesson, predict a change, explain it back, one question alone.",
    "try": "Sliders for the parts, with the live waves.",
    "scope": "A practice oscilloscope. The tutor can set it up, or break the settings for the student to repair.",
    "play": "Games: draw your guess, find the fault, beat the neural net.",
    "measure": "The table where the student types measured values and gets them checked. It also takes a photo of a real scope, or a CSV file.",
    "report": "Readings of the whole lab, a text box, and the button that downloads the report as a PDF. The lab viva for two partners is here too.",
}
NUMBER = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten".split())}
ORDER = {w: n for n, w in enumerate("zeroth first second third fourth fifth sixth seventh eighth".split())}
DULL = set("a an the of on in to with and for by its my me this that circuit lab experiment through added across".split())
# A topic that names no circuit title still belongs somewhere.
TOPICS = (
    (r"mosfet|\bmos\b|\bnmos\b|field.?effect", "5"),
    (r"differential|diff.?pair|long.?tail", "7"),
    (r"frequency response|bandwidth|\bbode\b|low.?end|roll.?off", "6"),
    (r"small.?signal|\bgain\b.*transistor|amplifier", "4"),
    (r"op.?amps?|operational", "8"),
    (r"regulator|power suppl|ripple|smoothing|rectifiers", "2"),
    (r"bias|transistors?\b|\bbjts?\b", "3"),
    (r"diodes?\b|half.?wave", "1"),
    (r"filter|low.?pass|\brc\b", "RC"),
)


class Place:
    """One circuit, where it lives, and how far this student is with it."""

    def __init__(self, home, n, lab, section, key, session):
        self.home, self.n, self.lab, self.key = home, n, lab, key
        self.title = (section and section.title) or lab.title
        self.taught = key in CIRCUITS
        self.lesson = self.taught or bool(key and as_written(lab))
        self.hook = CIRCUITS[key].question if self.taught else lab.config.get("hook") or lab.summary
        self.session, self.rows = session, latest(session) if session else {}

    @property
    def code(self):
        return f"{self.home.code}.{self.n}"

    @property
    def right(self):
        return sum(r["status"] == "inside" for r in self.rows.values())

    def readings(self):
        """Every row of the Measure page, and what is known about it. No expected values."""
        found = []
        for i, f in enumerate(self.lab.readings):
            row, typed = {"row": f.get("label", "Reading")}, self.rows.get(str(i))
            if typed is None:
                row["state"] = "empty"
            else:
                row["typed"] = f"{typed['value']:.4g}"
                row["state"] = {"inside": "right", "borderline": "close"}.get(typed["status"], "wrong")
                if row["state"] == "wrong":
                    row["probably"] = evidence.meaning(self.full(), i, str(typed["value"])).get("say", "")
            found.append(row)
        return found

    def full(self):
        """The record with its stored simulation. The light list leaves it out."""
        return type(self.lab).objects.get(pk=self.lab.pk)

    def questions(self):
        done = (self.session.progress if self.session else {}) or {}
        return [
            {"question": q.get("text", ""), "state": "right" if done.get(str(n), {}).get("correct") else "open", "hints_used": done.get(str(n), {}).get("level", 0)}
            for n, q in enumerate(self.lab.questions)
        ]


class Home:
    def __init__(self, code, title, number, summary, mode):
        self.code, self.title, self.number, self.summary, self.mode = code, title, number, summary, mode
        self.places = []

    @property
    def name(self):
        return self.number or self.title

    def next(self):
        """The first circuit that still has something to measure."""
        there = [p for p in self.places if p.key]
        return next((p for p in there if p.right < len(p.lab.readings)), there[0] if there else None)


class World:
    def __init__(self, user):
        self.user = user
        shelf = course.shelves(user, light=True)
        keys = {lab.pk: k for k, lab in course.keys(shelf, user).items()}
        sessions = {s.lab_id: s for s in Session.objects.filter(student=user).prefetch_related("entries")}
        self.homes, self.exams, singles = [], [], 0
        for lab_id, a, pol, rows in shelf:
            number = a.config.get("number", "") if a else ""
            m = re.fullmatch(r"Experiment (\d+)", number)
            title = a.title if a else "More circuits" if lab_id == course.MORE else rows[0][0].title
            if pol["mode"] == "exam" and not pol["results_released"]:
                self.exams.append(self._exam(title, pol, a, rows, sessions))
                continue
            singles += not m
            code = m[1] if m else "RC" if title == course.BASICS[0] else "M" if lab_id == course.MORE else f"L{singles}"
            summary = a.summary if a else "Labs from other courses, and the basics." if lab_id == course.MORE else rows[0][0].summary
            h = Home(code, title, number, summary, pol["mode"])
            h.places = [Place(h, n, lab, section, keys.get(lab.pk), sessions.get(lab.pk)) for n, (lab, section) in enumerate(rows, 1)]
            self.homes.append(h)
        self.notes = {n.lab_id: n for n in StudyNote.objects.filter(student=user).order_by("updated")}

    def _exam(self, title, pol, a, rows, sessions):
        saved = sum(len(latest(sessions[lab.pk])) for lab, _ in rows if lab.pk in sessions)
        sent = bool(a and AssignmentProgress.objects.filter(student=self.user, assignment=a, submitted_at__isnull=False).exists())
        return {
            "title": title, "circuits": [(s and s.title) or lab.title for lab, s in rows],
            "attempts_per_reading": pol["max_attempts"], "hints": pol["max_hints"], "handed_in": sent,
            "readings": f"{saved} of {sum(len(lab.readings) for lab, _ in rows)} saved",
        }  # fmt: skip

    # ---- finding a circuit

    @property
    def places(self):
        return [p for h in self.homes for p in h.places]

    def at(self, key):
        return next((p for p in self.places if p.key == key), None) if key else None

    def circuit(self, place):
        return course.circuit_for(place.key, place.lab)

    def code(self, text):
        """'5.2', '5' or 'RC': what the model writes to name a place."""
        text = str(text or "").strip().upper().replace("EXPERIMENT", "").strip()
        home, _, n = text.partition(".")
        h = next((h for h in self.homes if h.code == home), None)
        if h is None:
            return next((p for p in self.places if p.key and p.title.upper() == text), None)
        if n.isdigit():
            return next((p for p in h.places if p.n == int(n) and p.key), None)
        return h.next()

    def find(self, text, here=None):
        """The place a sentence names, and whether it named a whole lab. (None, False) if it names none."""
        t = " " + re.sub(r"[^a-z0-9.µ ]+", " ", text.lower().replace("-", " ").replace("’", "'")) + " "
        t = re.sub(r"\b(" + "|".join(NUMBER) + r")\b", lambda m: str(NUMBER[m[1]]), t)
        spot = self.at(here)
        if spot and re.search(r"\b(next|following) (circuit|one|part|step)\b|\bnext\b *(please)? *$", t):
            i = self.places.index(spot)
            return next(((p, False) for p in self.places[i + 1 :] if p.key), (None, False))
        if spot and re.search(r"\b(previous|last) (circuit|one|part|step)\b|\bgo back 1\b", t):
            i = self.places.index(spot)
            return next(((p, False) for p in reversed(self.places[:i]) if p.key), (None, False))
        home = re.search(r"\b(?:experiments?|labs?|exp|ee315)\.? ?(?:number |no\.? ?)?(\d+)\b", t)
        order = re.search(r"\b(" + "|".join(ORDER) + r"|last) (?:circuit|part|1)\b|\b(?:circuit|part) (\d+)\b", t)
        h = next((h for h in self.homes if home and h.code == home[1]), None)
        if home and h is None:
            return None, True
        if order and (h or spot):
            there = (h or spot.home).places
            n = len(there) if order[1] == "last" else ORDER.get(order[1]) or int(order[2] or 0)
            p = next((p for p in there if p.n == n and p.key), None)
            return p, False
        if h:
            return h.next(), True
        named = self._by_title(t)
        if named:
            return named, False
        topic = next((code for words, code in TOPICS if re.search(words, t)), None)
        h = next((h for h in self.homes if h.code == topic), None)
        if h is None:
            return None, False
        return next((p for p in h.places if p.taught and p.key), None) or h.next(), True  # an animated lesson first

    def _by_title(self, t):
        said, best = set(re.findall(r"[a-z0-9µ]+", t)), []
        said |= {w[:-1] for w in said if w.endswith("s") and len(w) > 3}
        for p in self.places:
            words = [w for w in re.findall(r"[a-z0-9µ]+", p.title.lower().replace("-", " ")) if w not in DULL]
            hit = [w for w in words if w in said]
            if p.key and words and (len(hit) == len(words) or (len(hit) >= 2 and len(hit) / len(words) >= 0.5) or any(w in RARE and w in said for w in words)):
                best.append((len(hit) / len(words), len(hit), -len(words), p))
        return max(best, key=lambda b: b[:3])[3] if best else None

    # ---- for the model

    def map(self):
        """All labs in a few hundred words."""
        return [
            {"id": h.code, "name": h.name, "about": f"{h.title}. {h.summary}"[:150],
             "circuits": [f"{p.code} {p.title}" + ("" if p.key else " (closed until the exam is handed in)") for p in h.places]}
            for h in self.homes
        ]  # fmt: skip

    def record(self):
        """What this student has done, and where it went wrong."""
        done, wrong = {}, []
        for h in self.homes:
            total, right = sum(len(p.lab.readings) for p in h.places), sum(p.right for p in h.places)
            if any(p.rows for p in h.places):
                done[h.name] = f"{right} of {total} readings right"
            for p in h.places:
                for r in p.readings() if p.rows and p.key else ():
                    if r["state"] == "wrong" and len(wrong) < 6:
                        wrong.append({"circuit": f"{p.code} {p.title}", **r})
        shaky = [f"{p.code} {p.title}: {self.notes[p.lab.pk].missing}" for p in self.places if p.lab.pk in self.notes and self.notes[p.lab.pk].missing]
        return {
            "started": done or "nothing yet",
            "wrong_readings": wrong,
            "ideas_still_missing": shaky[-5:],
            "exams": self.exams or "none open",
        }

    def here(self, key, page):
        p = self.at(key)
        if p is None:
            return {"page": "home, the list of all labs"}
        after = self.places[self.places.index(p) + 1 :]
        return {
            "circuit": f"{p.code} {p.title}", "lab": f"{p.home.name}: {p.home.title}", "page": page or "try",
            "next_circuit": next((f"{q.code} {q.title}" for q in after if q.key), "none, this is the last one"),
            "readings_to_type": p.readings(), "prelab": p.questions(), "has_animated_lesson": p.lesson,
        }  # fmt: skip

    def welcome(self, place, whole):
        """What to say when a lab opens."""
        h = place.home
        if not whole or len(h.places) < 2:
            return f"{place.title}. {place.hook}"
        many = NAMES.get(len(h.places), len(h.places))
        return f"{h.name} is {h.title}. {many} circuits, and we start with the {_soft(place.title)}." if h.number else f"{h.title}. We start with the {_soft(place.title)}."

    def judge(self, key, value, text=""):
        """A reading the student says out loud: which row it belongs to, and if it fits."""
        p, t = self.at(key), text.lower()
        lab, best = p.full(), None
        for i, f in enumerate(lab.readings):
            label = f.get("label", "").lower()
            words = [w for w in re.findall(r"[a-zµω0-9.]+", label) if len(w) > 2 or w[0].isdigit()]
            score = sum(w in t for w in words) + 0.5 * bool(re.search(METRIC_WORDS.get(f["metric"], r"(?!)"), t))
            fits = evidence.meaning(lab, i, str(value))["fits"]
            rank = (score, fits, -i)
            if best is None or rank > best[0]:
                best = (rank, i, f, fits)
        if best is None:
            raise ValueError("This circuit has no readings.")
        _, i, f, fits = best
        name = _soft(f["label"])
        said = f"Yes, that fits: {name}." if fits else f"For {name}, not yet. {evidence.meaning(lab, i, str(value))['say']}"
        return {"row": i, "fits": fits, "say": said}

    # ---- without a model: facts about the app and the record

    def _about_here(self, p, t):
        if re.search(r"(which|what) (experiment|lab)\b.*(this|from|are we|am i)|where am i", t):
            return f"This is {p.home.name}, {_soft(p.title)}."
        if re.search(r"what.*(after|next)|what comes", t):
            i = self.places.index(p)
            q = next((q for q in self.places[i + 1 :] if q.key), None)
            return f"Next is the {_soft(q.title)}. {q.hook}" if q else "This is the last one."
        if re.search(r"what.*\bmeasure\b|which (readings|values)", t) and p.lab.readings:
            open_rows = [r["row"] for r in p.readings() if r["state"] != "right"]
            if not open_rows:
                return "Everything here is measured and right."
            return f"{'Still' if p.right else 'You need'} {len(open_rows)} {'reading' if len(open_rows) == 1 else 'readings'}{' to go' if p.right else ''}. First: {_soft(open_rows[0])}. Type it on the Measure page."
        if re.search(r"what is (this|it|the circuit).*for|purpose|what does (this|the) (circuit|lab) do", t):
            return p.lab.summary
        return None

    def answer(self, text, here=None):
        t, spot = text.lower(), self.at(here)
        numbers = re.findall(r"experiments? (\d)", re.sub(r"\b(" + "|".join(NUMBER) + r")\b", lambda m: str(NUMBER[m[1]]), t))
        named = [h for n in dict.fromkeys(numbers) for h in self.homes if h.code == n]
        if named and re.search(r"\bwhat\b|differen|compare|about|which", t):
            return " ".join(f"{h.name} is {h.title}. {h.summary}" for h in named[:2])
        about = spot and self._about_here(spot, t)
        if about:
            return about
        rows = [r for p in self.places if p.rows and p.key for r in [(p, x) for x in p.readings()]]
        if re.search(r"(what|which|where).*(wrong|mistake|weak|missing)|my mistakes", t):
            bad = [(p, r) for p, r in rows if r["state"] == "wrong"]
            if not bad:
                return "Nothing is wrong right now. Every value you typed fits." if rows else "You have not typed any readings yet, so there is nothing to correct."
            p, r = next(((p, r) for p, r in bad if p.key == here), bad[0])
            more = f" That is one of {len(bad)}." if len(bad) > 1 else ""
            return f"In {p.title}, {_soft(r['row'])}. You typed {r['typed']}. {r['probably']}{more}"
        if re.search(r"exam", t) and re.search(r"attempt|tries|how many|hint|is there|when|help", t) and self.find(text)[0] is None:
            if not self.exams:
                return "No exam is open right now."
            e = self.exams[0]
            return f"{e['title']} is open. You get {e['attempts_per_reading'] or 'unlimited'} attempts for each reading and {e['hints'] or 'no'} hint{'' if e['hints'] == 1 else 's'}."
        if re.search(r"how many (experiments|labs|circuits)", t):
            return f"There are {len(self.homes)} labs with {len(self.places)} circuits."
        if re.search(r"(where|how).*(report|pdf)", t):
            return "Open the Report page of any circuit. It collects the numbers of the whole lab, and you download it there as a PDF."
        if re.search(r"(where|how).*(type|enter|write|put|check).*(reading|result|measure|value|number)", t):
            return "On the Measure page of the circuit. Type the number, press Check, and I'll tell you if it fits."
        if re.search(r"photo|picture|csv|file", t):
            return "Yes. The Measure page has a button for a photo of your scope, and one for a CSV file."
        if re.search(r"(what|where).*(first|start|begin|next)|what should i do", t):
            p = self.suggest()
            return f"I'd go to {p.home.name}, {_soft(p.title)}. {p.hook}" if p else "Pick any circuit on the home screen."
        return None

    def suggest(self):
        """Where to go next: something started and not finished, then the first untouched circuit."""
        there = [p for p in self.places if p.key and p.lab.readings]
        begun = [p for p in there if p.rows and p.right < len(p.lab.readings)]
        return next(iter(begun or [p for p in there if not p.rows]), None)


    def sessions_to_study(self):
        """Up to three sessions worth doing now: a wrong reading, a missing idea, something new."""
        found, there = [], [p for p in self.places if p.key]
        add = lambda p, kind, why: found.append({"key": p.key, "kind": kind, "title": p.title, "lab": p.home.name, "why": why})  # noqa: E731
        for p in there:
            bad = next((r for r in p.readings() if r["state"] == "wrong"), None) if p.rows else None
            if bad:
                add(p, "fix", f"You typed {bad['typed']} for {_soft(bad['row'])}. {(bad['probably'] or 'It does not fit yet.').split('. ')[0].rstrip('.')}.")
        for p in there:
            note = self.notes.get(p.lab.pk)
            if note and note.missing and all(f["key"] != p.key for f in found):
                add(p, "again", f"One idea was missing: {_soft(note.missing)}.")
        seen = {f["title"] for f in found}  # an import or a library copy may share its title with a circuit of the course
        fresh = [p for p in there if p.lab.pk not in self.notes and p.right < max(1, len(p.lab.readings)) and not (p.title in seen or seen.add(p.title))]
        fresh.sort(key=lambda p: (not p.rows, not p.home.number, p.n))  # what you started, then the first circuit of each experiment
        del found[2:]
        for p in fresh[: 3 - len(found)]:
            add(p, "new", p.hook)
        return found


METRIC_WORDS = {"vpp": r"swing|ripple|peak.to.peak|\bvpp\b", "offset": r"average|mean", "rms": r"\brms\b", "dc": r"\bdc\b|collector|output|meter", "gain": r"gain|decibel|\bdb\b", "phase": r"phase|degree", "frequency": r"hertz|\bhz\b|frequenc"}
RARE = {"zener", "comparator", "integrator", "differentiator", "follower", "mirror", "miller", "divider", "limiter", "inverter"}
NAMES = {2: "Two", 3: "Three", 4: "Four", 5: "Five", 6: "Six", 7: "Seven"}


def _soft(title):
    """'Zener regulator' inside a sentence, but 'NMOS inverter' and 'RC filter' stay as they are."""
    return title if re.match(r"[A-Z]{2}", title) else title[0].lower() + title[1:]

