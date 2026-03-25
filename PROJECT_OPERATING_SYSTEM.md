# Project Operating System

## North Star
Build a 24/7 market intelligence engine for Polymarket that discovers, validates, and monitors repeatable edges through analytics, rankings, paper portfolios, and optional manual decision support.

This is the long-term vision. It stays fixed. It does not mean live automated order placement is part of the current build.

## Reality Check
This project should be treated as:
- a research engine
- a paper-trading and ranking system
- a manual decision-support tool

This project should not currently be treated as:
- a live auto-betting engine
- an execution bot
- a jurisdiction-agnostic trading system

The current operating assumption is that PSE should create insight and evidence without depending on automated Polymarket order placement.

## Current Objective
Use PSE to determine which category is the best first specialization target by comparing:
- signal density
- trader breadth
- short-horizon follow-through
- interpretability

This is the only thing the project is trying to prove right now.

## Definition Of Done
The current objective is complete only when all 4 questions can be answered clearly:

1. Which category is the strongest candidate?
2. Why is it stronger than the others?
3. Which signal type looks most informative in that category?
4. Which trader or trader archetype matters most there?

If those answers are not clear, the objective is not done.

## Parking Lot
These are valid future ideas, but they are not active work right now:

- full auto-betting
- live execution system
- capital allocation engine
- ML training pipeline
- cross-category strategy engine
- external data fusion at scale
- autonomous 24/7 deployment
- portfolio optimization layer
- arbitrage engine
- category-specific model families for every Polymarket vertical

They are deferred, not rejected.

## Tonight's Finish Line
By the end of tonight, the project is considered in a good state if all of the following are true:

1. The repo clearly explains what PSE is and is not.
2. The dashboard can identify the current active category winner.
3. The dashboard can identify the strongest current wedge inside Sports.
4. The repo is clean enough to initialize and hand off to GitHub.

That is the finish line for tonight. Not "build the final machine."

## This Week Only
Only work on things that help category selection.

Allowed:
- category diagnostics
- better category tagging
- better category summaries
- signal-type comparisons by category
- trader comparisons by category
- cleaner evaluation metrics

Not allowed:
- execution features
- more automation ideas
- unrelated dashboard growth
- full Sports specialization unless the data justifies it
- broad architecture expansion for later stages
- live execution planning

## Decision Filter
Before doing any work, ask:

Does this directly help identify the best first category?

If yes, do it.
If no, put it in the Parking Lot.

## Personal Rule
When a bigger idea appears, do not switch the active project.

Write the idea down in the Parking Lot, then return to the Current Objective.

## Plain-English Version
The project is not:

"build the final machine tonight."

The project is:

"finish the current proof step without getting pulled into the next one."
