from pathlib import Path

from brain.hubs import Hub
from brain.route import route


def hub(name):
    return Hub(name, Path(f"{name}.md"), "area", "active", f"{name} hub")


HUBS = [hub("Career & Opportunities"), hub("Sport"), hub("Plantly")]
VECS = {"Career & Opportunities": [1.0, 0.0, 0.0, 0.0], "Sport": [0.0, 1.0, 0.0, 0.0], "Plantly": [0.0, 0.0, 1.0, 0.0]}


class Fake:
    def __init__(self, raw, new_vec=(0.0, 0.0, 0.0, 1.0)):
        self.raw, self.new_vec = raw, list(new_vec)

    def embed(self, texts, kind):
        return [self.new_vec if ":" in t else [0.3, 0.3, 0.3, 0.0] for t in texts]

    def chat_json(self, s, u, schema):
        base = {"reason": "r", "fits_existing": True, "subjects": [], "new_subject_name": "",
                "new_subject_type": "", "new_subject_description": "", "confidence": 0.9}
        return {**base, **self.raw}


def test_at_most_two_subjects():
    p = route("x", HUBS, VECS, Fake({"subjects": ["Plantly", "Sport", "Career & Opportunities"]}))
    assert p.subjects == ["Plantly", "Sport"]


def test_new_subject_close_to_existing_hub_is_replaced_by_it():
    raw = {"fits_existing": False, "new_subject_name": "Job Opportunities", "new_subject_type": "area",
           "new_subject_description": "offres d'emploi"}
    p = route("un recruteur m'a écrit", HUBS, VECS, Fake(raw, new_vec=(0.9, 0.1, 0.0, 0.0)))
    assert p.subjects == ["Career & Opportunities"] and p.new_subject is None
    assert "Job Opportunities" in p.reason


def test_genuinely_new_subject_is_kept():
    raw = {"fits_existing": False, "new_subject_name": "Travel", "new_subject_type": "area",
           "new_subject_description": "voyages"}
    p = route("weekend à Lisbonne", HUBS, VECS, Fake(raw, new_vec=(0.0, 0.0, 0.1, 1.0)))
    assert p.subjects == [] and p.new_subject["name"] == "Travel"


def test_unclear_note_gets_no_proposal():
    p = route("4219b", HUBS, VECS, Fake({"fits_existing": False}))
    assert p.subjects == [] and p.new_subject is None and p.confidence == 0.0
