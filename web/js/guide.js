import { parseHash } from "./util.js";

const overview = [
  [".pick-outcomes", "Choose where to start", "Open the suggestions to plan an adapter, or choose tasks ready for review."],
  [".pick-path", "See which entries made it through", "Select a count to see the entries at that stage. Search the list to follow one benchmark."],
  ["[data-stage=priority] footer a", "Check the criteria", "Follow this link to the star definitions in About. The other panels link to their selection rules."],
  [".map-head .seg", "Explore a domain", "Switch between priority and Harbor status. Select a square to open the benchmark."],
];

function indexSteps() {
  const filter = document.getElementById("sb-toggle")?.offsetHeight
    ? ["#sb-toggle", "Narrow the list", "Open Filters to choose a domain, priority or Harbor status. Tap View results to return."]
    : ["#sb-q", "Narrow the list", "Search within the index, then narrow the matches by domain or priority."];
  return [
    filter,
    ["#reading", "Choose a review status", "Select a group to see which benchmarks qualified, were set aside or still need review."],
    ["#cb .nm-t", "Inspect an entry", "Open a name to see the task description, results and sources."],
    ["#cb .cmp-btn", "Compare entries", "Add up to three benchmarks, then open the comparison at the bottom of the page."],
    ["#csv-btn", "Save your selection", "Download the filtered list as a CSV."],
  ];
}

function benchmark() {
  if (document.querySelector("#bp .series-choice")) return [
    ["#bp .chosen-edition h3", "Start with a recommended edition", "Open the edition name to see its tasks, results and next step."],
    ["#bp .overlap", "Check for overlap", "Follow a related edition to see what it shares with the selected one."],
    ["#bp .kids a", "Compare versions", "Each row pairs a version with its own rating and results. Open a row for the evidence."],
  ];
  if (!document.querySelector("#bp .prio")) return [
    ["#bp .itags", "Check the review status", "Look here to see whether the entry has been assessed."],
    ["#bp .state-note", "Read the reason", "Check what held up the review or which related entry to use."],
    ["#bp .links .lk", "Check the original", "Open the source to verify the edition and available materials."],
    [".bpage .back", "Return to the list", "Go back to your selection to inspect another entry."],
  ];
  return [
    ["#bp .prio-top", "Read the priority", "Start with the sampling recommendation for this edition. The reasoning follows below."],
    ["#bp .next-action", "Follow the recommendation", "Open this link to see which tasks to review or which adapter to work on."],
    ["#bp .review-path summary", "Trace the decision", "Expand the evidence to check the task requirements and the reported findings."],
    ["#bp .performance .result-heading", "Check the score", "Match the result to its metric and task set. How to read scores explains which results are comparable."],
    ["#bp .latest-model", "Check model recency", "Compare the latest dated model in these sources with the strongest full-set result. Check the metric before comparing numbers."],
  ];
}

function adapters() {
  const tab = [".vtab[aria-selected=true]", "Choose a list", "Check existing work in Adapter List, find work in Suggestions or browse releases in Harbor format."];
  if (document.querySelector("#sfind")) return [
    tab,
    ["#slv", "Filter by priority", "Choose a star level to narrow the suggestions."],
    ["#skind", "Find a version", "Switch between main entries and individual versions."],
    [".scard .sc-h", "Inspect a suggestion", "Open a card to check task access, grading and related work before starting."],
  ];
  if (document.querySelector("#ffind")) return [
    tab,
    ["#ffind", "Find a release", "Search for the benchmark, then check the edition in the results."],
    [".fmt tbody td:last-child", "Open the release", "Follow the release link to inspect the tasks and grading files."],
  ];
  return [
    tab,
    ["#sheet", "Choose a sheet", "Current groups repeated rows by version. Select a sheet to inspect its original rows."],
    ["#check", "Check uncertain matches", "Use Needs review to find matches or statuses that need confirmation."],
    ["#tfind", "Look up existing work", "Search for a benchmark and follow its pull request to check progress."],
  ];
}

function steps() {
  switch (parseHash().parts[0]) {
    case "b": return benchmark();
    case "area": return indexSteps();
    case "adapters": return adapters();
    case "search": return [
      ["#nav-wrap input", "Refine the search", "Try a specific version or entry ID to distinguish similar names."],
      [".results .nm-t", "Inspect a match", "Open the name to check the source and the task set."],
      [".results .hb", "Check Harbor", "Read the badge to see whether a Harbor release is available."],
    ];
    case "new": return [
      ["#range", "Choose a time window", "Filter entries by when they first appeared in the pool."],
      [".digest .dg-n", "Inspect an arrival", "Open a name to see the review and its sources."],
      [".daysp .p-h", "Explore one day", "Select a bar to filter by day. Select it again to clear the filter."],
    ];
    case "about": {
      const chart = document.querySelector("#flow .flow-list").offsetHeight ? ".flow-list" : "svg";
      return [
        [chart + " [data-node=facts]", "Follow the review process", "Select Reviewed to highlight the source review step below."],
        [".defs > div:first-child", "Explore a priority group", "Select a star level to see the entries in that group."],
        ["[data-explain=results] h2", "Check how to read a result", "Use this section to check the task set, metric and dates behind a reported score."],
      ];
    }
    default: return overview;
  }
}

export function guide() {
  Tour.page({ steps: steps(), labels: { skip: "Exit" } });
}
