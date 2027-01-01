Identify the requested evaluation from its sources. The catalogue is a lead. Read methods, table headings, footnotes and release notes together.

Define populations by the work being scored, the split or track, and the scoring rule. Give each a short unique id, a descriptive name, its use, the unit and scoring in protocol, count_id and refs. Record independently reported evaluation sets, including a development set used for model comparisons or a separate competition final. Exclude training, demonstrations, difficulty slices, system settings and later editions. Do not add overlapping sets together. Identical sizes do not establish identical tasks.

Use id "main" for the one population to compare across general models. Apply this order:
1. Honor the requested release, split or track exactly, even if another is newer.
2. Within it, prefer the official evaluation used to compare general models or agents. When general models have a dedicated evaluation and contest submissions use another set, keep the contest separate. A development set or an example command does not supersede the general comparison.
3. Otherwise use the official test, or the main study comparison if there is no test. When independent tracks have no common comparison or identity is unresolved, omit "main". Keep the supported tracks and explain the ambiguity.

In evaluation, describe that choice in two short sentences. Distinguish the closest alternative by purpose. For a family name, use the original evaluation documented by the supplied sources unless they identify a different referent. Never silently substitute a release, adaptation or software build. A named successor, track or subset is an edition even without a changelog. Record its name, kind (initial, patch, revision, track or subset) and distinguishing work. Leave edition null if unidentified. Use compared_to only for documented comparisons. Classify tasks, environment and grading as same, changed or unknown.

Describe what counts as one item, what earns credit and how attempts and parts combine. If an item can earn partial credit, explain what the published score averages. Distinguish a rule required of everyone from one system's configuration. When the rules for a complete solution and the published scoring formula differ, describe both. Leave missing details open.

For count_id, select a printed number ID for the exact number of distinct scored items in that population. Trace it to the correct row and column. Exclude repeats, annotations, systems and counts in other units. For collection_count_id use a separately documented, broader total in the same unit. Leave unknown, rounded, abbreviated, conflicting or calculated totals null. A known size for one population remains valid when others have separate sizes. Use ordinary words and actual quantities in prose. Never print internal IDs in prose.

Cite original passage IDs in each population's refs, including the evidence for its role and rules. In refs.evaluation cite the passages needed to distinguish the populations. Return [] for populations if none can be established.
