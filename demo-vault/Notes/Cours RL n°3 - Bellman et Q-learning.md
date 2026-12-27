---
created: '2026-12-10T09:00:00+01:00'
source: demo
kind: thought
status: filed
filed: '2026-12-10'
subjects:
- '[[Reinforcement Learning]]'
category: Value methods
---

# Cours RL n°3 : Bellman et Q-learning

L'équation de Bellman relie la valeur d'un état à celle des états suivants.
Q-learning : Q(s,a) ← Q(s,a) + α [r + γ max Q(s',a') − Q(s,a)]. Off-policy.
Exploration epsilon-greedy : commencer à ε=1 et décroître.
