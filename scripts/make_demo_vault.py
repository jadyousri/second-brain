"""Generate the synthetic demo vault (fictional persona "Alex"), then let the real pipeline run on it.

    uv run python scripts/make_demo_vault.py /tmp/demo-vault      # build the raw vault
    BRAIN_VAULT=/tmp/demo-vault brain run                         # routing, hub pages, answers, @ai

Everything here is invented. The structure mirrors a real setup: group containers (School,
Personal, Work & Career), parents with sub-groups (Entrepreneurship › Ventures), courses under
School › Current studies, notes with a `category` subdivision, readable file names.
"""

from __future__ import annotations

import os
import sys
import time
from datetime import date
from pathlib import Path

from brain import frontmatter
from brain.setup import init_vault
from brain.subjects import Subject, create_subject

DAY = date.today()  # the daily note is today's, so its `?` question is answered on the first run

# (subject, container folder or None). Containers are created first; children find them by name.
CONTAINERS = [
    Subject("School", "area", "Studies: current programme, past courses, school admin."),
    Subject("Personal", "area", "Personal life: culture, lifestyle, sport, wishlist."),
    Subject("Work & Career", "area", "Jobs, internships and career opportunities."),
    Subject("Entrepreneurship", "area", "Business ideas, research and ventures.",
            aliases=["Entrepreneuriat", "business ideas"], keywords=["startup", "idée", "marché"]),
]
GROUP_ONLY = {"School", "Personal", "Work & Career"}  # containers only; Entrepreneurship also gets ideas

SUBJECTS = [
    Subject("Reinforcement Learning", "course", "Cours d'apprentissage par renforcement : MDP, Q-learning, policy gradient.",
            aliases=["RL", "Apprentissage par renforcement"], keywords=["MDP", "Q-learning", "Bellman"],
            parent="School", group="Current studies"),
    Subject("Data Visualisation", "course", "Course on visual encoding, dashboards and storytelling with data.",
            aliases=["Dataviz"], keywords=["chart", "dashboard", "Tufte"], parent="School", group="Current studies"),
    Subject("Statistics (past courses)", "course", "Bachelor statistics: tests, regression, sampling.",
            aliases=["Stats"], status="past", parent="School", group="Previous studies"),
    Subject("Plantly", "business", "Appli mobile qui rappelle quand arroser ses plantes, avec abonnement premium.",
            aliases=["plant app"], keywords=["app", "abonnement", "users"], parent="Entrepreneurship", group="Ventures"),
    Subject("Sport", "area", "Entraînements, objectifs physiques, course à pied.", aliases=["training"],
            parent="Personal", group="Lifestyle"),
    Subject("Culture", "topic", "Films, livres, séries et expos à voir ou déjà vus.", aliases=["Movies", "Books"],
            parent="Personal", group="Culture & wishlist"),
    Subject("Career & Opportunities", "area", "Job search, internships, networking, CV.", aliases=["Carrière"],
            parent="Work & Career"),
]

# file name: (subjects, category, text)
NOTES = {
    "Cours RL n°3 - Bellman et Q-learning": (["Reinforcement Learning"], "Value methods",
        "# Cours RL n°3 : Bellman et Q-learning\n\nL'équation de Bellman relie la valeur d'un état à celle des "
        "états suivants.\nQ-learning : Q(s,a) ← Q(s,a) + α [r + γ max Q(s',a') − Q(s,a)]. Off-policy.\n"
        "Exploration epsilon-greedy : commencer à ε=1 et décroître."),
    "Cours RL n°4 - Policy gradient": (["Reinforcement Learning"], "Policy methods",
        "# Cours RL n°4 : Policy gradient\n\nREINFORCE : on optimise directement la politique.\n"
        "Variance élevée → utiliser une baseline (souvent V(s))."),
    "Dashboard design rules": (["Data Visualisation"], "",
        "# Dashboard design rules\n\nOne question per chart. Start the y-axis at zero for bars. "
        "Put the most important number top-left. Avoid more than 6 colours."),
    "Plantly pricing": (["Plantly"], "Business model",
        "# Plantly pricing\n\nGratuit jusqu'à 5 plantes, premium 2,99 €/mois.\n"
        "Concurrent principal : 9 €/mois. Tester un essai gratuit de 14 jours."),
    "Retours bêta-testeurs Plantly": (["Plantly"], "Product",
        "# Retours bêta-testeurs\n\n6 testeurs : notifications trop fréquentes ; ils veulent identifier "
        "une plante par photo."),
    "Idée - abonnement box de graines": (["Entrepreneurship"], "Ideas",
        "Une box mensuelle de graines adaptée à la saison et à la région. À croiser avec Plantly ?"),
    "Objectif 10 km": (["Sport"], "Running",
        "Objectif : 10 km en moins de 50 min avant avril. 3 sorties/semaine, dont une fractionnée."),
    "Films à voir": (["Culture"], "Movies",
        "- Dune : deuxième partie\n- Past Lives\n- Le Règne animal"),
    "Préparer entretien data analyst": (["Career & Opportunities"], "Interviews",
        "Revoir SQL (window functions), préparer 2 histoires STAR, relire le projet Plantly."),
}
TASK = ("Renouveler le passeport", "Avant mars : photo + formulaire en ligne + RDV mairie.")

INBOX = {  # left for the pipeline to route
    "2026-12-24-090000-idee-meteo": "Idée : bot qui envoie la météo du jour + quoi porter, pour Plantly "
                                    "aussi (arroser moins s'il pleut).",
    "2026-12-24-091500-scratch-pitch": "pitch plantly en 3 phrases?? probleme les gens oublient d'arroser, "
                                       "solution rappels intelligents, marché 10M foyers fr avec plantes\n"
                                       "@ai improve",
}
DAILY_NOTES = "- Idée : un mode « vacances » dans Plantly qui prévient un voisin\n? What do I know about Q-learning?\n"


def _container(v: Path, s: Subject) -> None:
    p, _ = create_subject(v, s, DAY)
    dest = v / "Subjects" / s.name / f"{s.name}.md"
    dest.parent.mkdir(parents=True, exist_ok=True)
    p.rename(dest)
    if s.name in GROUP_ONLY:
        frontmatter.set_keys(dest, group_only=True)


def main(target: str) -> None:
    v = Path(target)
    v.mkdir(parents=True, exist_ok=True)
    init_vault(v)
    cfg = v / "System" / "config.toml"  # demo: run models on battery too
    cfg.write_text(cfg.read_text().replace("heavy_jobs_on_ac_only = true", "heavy_jobs_on_ac_only = false"))
    for s in CONTAINERS:
        _container(v, s)
    for s in SUBJECTS:
        create_subject(v, s, DAY)
    for i, (name, (subjects, cat, text)) in enumerate(NOTES.items()):
        meta = {"created": f"2026-12-{10 + i:02d}T09:00:00+01:00", "source": "demo", "kind": "thought",
                "status": "filed", "filed": f"2026-12-{10 + i:02d}", "subjects": [f"[[{s}]]" for s in subjects]}
        if cat:
            meta["category"] = cat
        (v / "Notes" / f"{name}.md").write_text(frontmatter.join(meta, f"\n{text}\n"), encoding="utf-8")
    meta = {"created": "2026-12-20T18:00:00+01:00", "source": "demo", "kind": "task", "status": "filed",
            "filed": "2026-12-20", "task": "open", "subjects": ["[[Personal]]"]}
    (v / "Notes" / f"{TASK[0]}.md").write_text(frontmatter.join(meta, f"\n{TASK[1]}\n"), encoding="utf-8")
    for name, text in INBOX.items():
        meta = {"created": f"2026-12-24T{name[11:13]}:{name[13:15]}:00+01:00", "source": "phone",
                "kind": "thought", "status": "inbox"}
        (v / "Inbox" / f"{name}.md").write_text(frontmatter.join(meta, f"\n{text}\n"), encoding="utf-8")
    from brain.daily import ensure_daily
    daily = ensure_daily(v, DAY)
    text = daily.read_text(encoding="utf-8")
    daily.write_text(text.replace("## Notes\n", "## Notes\n" + DAILY_NOTES, 1), encoding="utf-8")
    old = time.time() - 600  # "typed 10 minutes ago": commands and questions are past the quiet delay
    for p in list((v / "Inbox").glob("*.md")) + [daily]:
        os.utime(p, (old, old))
    for empty in ("Business", "Courses", "Areas"):  # legacy type folders, unused with the hierarchy
        d = v / "Subjects" / empty
        if d.exists() and not any(x.name != ".gitkeep" for x in d.iterdir()):
            for x in d.iterdir():
                x.unlink()
            d.rmdir()
    print(f"Demo vault ready: {v}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "demo-vault")
