"""Catalog labels and the text cues used to fill gaps in earlier screens."""

import re

# Area numbers and English subdomain names are part of saved Index links.
# Within each area, narrow cues precede general ones.
_DOMAINS = {
    1: ("Software Engineering", {
        "Performance Engineering": (
            r"performance engineering|speed up|speedups?|runtime (?:speed|performance)|latency|throughput|kernels?|cuda|"
            r"gpu (?:code|programming)|code optimi[sz]ation|optimi[sz]\w* (?:\w+ ){0,2}(?:code|programs?|kernels?|performance|"
            r"memory)"),
        "Systems & Infrastructure": (
            r"cloud.native|root cause|production (?:incidents?|failures?)|system administration|observability|telemetry|"
            r"tracing|service failures?|servers?|networking|operating systems?|kernel drivers?|distributed systems?|kubernetes|"
            r"infrastructure|deployment|containeri[sz]\w*|devops"),
        "Testing & QA": (
            r"software testing|test (?:generation|automation)|(?:generate|write|construct) (?:\w+ ){0,3}tests?|fuzz\w*|"
            r"(?:discover|report|detect|find) (?!and fix)(?:\w+ ){0,3}bugs?"),
        "Code Understanding": (
            r"code (?:understanding|reasoning|search|retrieval|summari[sz]ation)|understand\w* (?:source )?code|"
            r"program comprehension|reverse engineering|program analysis|predict\w* .{0,20}output|codebase understanding"),
        "Repo issue/test": (
            r"bugs?|program repair|patch(?:es|ing)?|pull requests?|github issues?|code review|refactor\w*|repositor(?:y|ies)|"
            r"codebases?|git|version control|merg\w* conflicts?|regressions?|software maintenance|migrat\w*"),
        "Build & Tooling": (
            r"compil\w*|build systems?|binaries|binary|toolchains?|debuggers?|dependency management|cli|command line|editors?|"
            r"vim|build errors?"),
        "Competitive/function": (
            r"competitive programming|algorithm\w*|function.level|coding problems?|programming (?:problems?|contests?)"),
        "Software Development": (
            r"code|coding|websites?|webpages?|web (?:apps?|development)|html|front.end|applications?|software (?:tasks?|"
            r"development|engineering)|game development|implement\w*|programming|scripts?|apps?|build .{0,18}(?:system|product)"),
        "Other": (""),
    }),
    2: ("Mathematics & Reasoning", {
        "Formal Proofs": (r"theorem prov\w*|proofs?|prov(?:e|ing) theorems?|lean ?4?|isabelle|rocq"),
        "Optimization": (r"optimi[sz]ation|linear programming|operations research|scheduling"),
        "Planning": (r"planning|plans?|action sequences?"),
        "Puzzles": (r"puzzles?|riddles?|sudoku|grid transformations?|arc.agi|brain ?teasers?"),
        "Mathematics": (
            r"math\w*|arithmetic|algebra\w*|geometr\w*|olympiad\w*|calculus|numerical|number theory|combinatorics|statistics|"
            r"probability|quantitative reasoning|counting|numeric\w* reasoning"),
        "Commonsense & Social Reasoning": (
            r"common ?sense|social|theory of mind|physical reasoning|everyday|intentions?|beliefs?|emotions?"),
        "Logical Reasoning": (
            r"logic\w*|deduct\w*|induct\w*|causal\w*|counterfactual\w*|symbolic|abstract reasoning|inference|"
            r"relational reasoning|spatial reasoning|constraints?|boolean|deduce|state tracking|reasoning chains?|"
            r"reasoning tasks?|multi.step reasoning|grounded reasoning"),
        "General Reasoning": (r"reasoning|academic questions|multiple.choice|chain of thought|solving problems|abductive"),
    }),
    3: ("Knowledge & Long Context", {
        "Deep Research": (r"deep research|research agents?|research reports?|multi.source synthesis|research questions?"),
        "Web Search": (r"web (?:search|browsing|agent\w*)|internet|open web|brows\w*|search engines?|online search"),
        "Memory": (
            r"memor(?:y|ies)|multi.session|personali[sz]\w*|remember\w*|retention|long.term|prior sessions?|"
            r"interaction histor\w*|recall information"),
        "Fact Checking": (
            r"fact.check\w*|factuality|factual (?:errors?|accuracy)|hallucinat\w*|misinformation|verify claims?|truthful\w*|"
            r"veracity"),
        "Long Context": (
            r"long.contexts?|long (?:documents?|texts?|inputs?|sequences?|conversations?|videos?|sessions?|horizon)|"
            r"context window|needle|[0-9]+k tokens?|book.length"),
        "Information Retrieval": (r"retriev\w*|rag|information seeking|search\w*|evidence|multi.hop|rank\w*|embedding\w*"),
        "General Knowledge": (
            r"knowledge|exams?|examination\w*|trivia|academic|subjects?|mmlu|multiple.choice|question answering|questions?|qa|"
            r"wikipedia"),
        "Forecasting": (r"forecast\w*|future (?:predict\w*|events?)"),
    }),
    4: ("Scientific Research", {
        "Research Reproduction": (r"replicat\w*|reproduc\w* (?:\w+ ){0,3}(?:papers?|research|results?|experiments?)|reproducibility"),
        "AI R&D & Self-Improvement": (
            r"machine learning|ml (?:research|engineering)|ai research|self.improvement|llm training|neural networks?|"
            r"model training|transformer\w*|mechanistic interpretability"),
        "Materials Science": (r"materials?|crystal\w*|alloys?"),
        "Life Sciences": (
            r"biolog\w*|proteins?|genom\w*|bioinformatics|genes?|genetic\w*|dna|rna|cells?|drug\w*|biomed\w*|biochem\w*|"
            r"neuroscience"),
        "Chemistry": (r"chemi\w*|molecul\w*|compounds?|reactions?|synthesis|spectra\w*"),
        "Physics": (r"physic\w*|quantum|astrophysic\w*|astronom\w*|cosmolog\w*|mechanics|condensed matter|thermodynamics"),
        "Earth & Environment": (
            r"earth|climate|weather|geolog\w*|atmospher\w*|ocean\w*|ecolog\w*|environmental|geoscience\w*|hydrolog\w*|"
            r"remote sensing|flood\w*|geospatial"),
        "Scientific Computing": (
            r"numerical|simulation\w*|equations?|pdes?|scientific (?:computing|code)|computational|write (?:code|programs?)|"
            r"scientific data|controllers?|circuits?"),
        "Research Methods": (
            r"experiments?|laboratory|lab|literature|research|scientific|hypothes\w*|papers?|scientists?|protocols?|peer review"),
    }),
    5: ("Agents, Tools & Systems", {
        "Multi-Agent Collaboration": (
            r"multi.agent|multiple agents|teams? of agents|cooperat\w*|coordination|collaborat\w*|negotiat\w*"),
        "Browser Use": (r"web (?:agents?|browsers?|navigation|tasks?)|websites?|web pages?|browsers?|web automation"),
        "Computer Use & GUI": (r"computer use|desktop|gui|user interfaces?|android|mobile|screenshots?|smartphones?|touchscreen"),
        "Terminal Use": (r"terminal\w*|shell|command.line|bash|linux"),
        "API & Tool Use": (r"apis?|tools?|mcp|function call\w*|model context protocol|function selection|agent skills?"),
        "User Interaction": (
            r"simulated users?|user(?:.s)? (?:preferences?|intents?|requests?|instructions?|constraints)|personali[sz]\w*|"
            r"human feedback|voice agents?|clarif\w*|convers\w*|dialog\w*|customer.service|human.agent"),
        "Workflow Automation": (
            r"workflow\w*|automation|business|enterprise|multi.application|applications?|productivity|office|files?|"
            r"software environments?|operational|operations|service tasks?|documents?"),
        "Planning & Execution": (
            r"plans?|planning|multi.step|long.horizon|sequential|decision.making|memory|reason and act|action sequences?|"
            r"retention|experience|lifelong|itinerar\w*|scheduling"),
    }),
    6: ("Data & Analytics", {
        "Spreadsheets": (r"spreadsheets?|excel|workbooks?|sheets?"),
        "Data Engineering": (
            r"pipelines?|database (?:administration|management|systems?)|data (?:engineering|clean\w*|quality|transformation|"
            r"integration|wrangling|extraction)|etl|annotation|extract\w*|remediat\w*"),
        "SQL & Databases": (r"sql|databases?|queries|relational|sparql|postgres\w*|dbt"),
        "Machine Learning": (r"machine learning|classification|predict\w*|train\w* models?|ml|regression"),
        "Statistics & Forecasting": (r"statistic\w*|time.series|forecast\w*|causal\w*|hypothes\w*|treatment effect\w*"),
        "Business Intelligence": (r"business|dashboards?|bi|enterprise|financial|kpis?"),
        "Data Analysis": (
            r"analys\w*|analyz\w*|analytic\w*|gis|spatial data|visuali[sz]\w*|data.science|tabular|tables?|charts?|"
            r"structured data"),
    }),
    7: ("Professional Domains", {
        "Law": (r"legal|laws?|lawyers?|attorneys?|judicial|court\w*|litigation|statutes?|juris\w*|regulatory compliance"),
        "Medicine": (
            r"medic\w*|clinic\w*|health\w*|oncolog\w*|disease\w*|wellbeing|wearable\w*|patients?|physicians?|doctors?|"
            r"hospitals?|radiolog\w*|diagnos\w*|surg\w*|dent\w*|psychiatr\w*|therap\w*|biomed\w*|radiograph\w*|nurs\w*|"
            r"pharma\w*"),
        "Finance & Economics": (
            r"financ\w*|economics?|bank\w*|backtest\w*|forex|stablecoin\w*|crypto\w*|monetar\w*|econometric\w*|macroeconom\w*|"
            r"trading|invest\w*|accounting|stocks?|portfolios?|insurance|audit\w*|tax\w*|securities|equity|credit"),
        "Education": (r"educat\w*|teach\w*|students?|classrooms?|learners?|tutor\w*|school\w*|curricul\w*|pedagog\w*"),
        "Customer Service": (r"customer\w*|service agents?|simulated users?|tickets?|sales|contact cent\w*|help ?desk|call.cent\w*"),
        "Public Administration": (
            r"public (?:policy|policies|administration|services?)|governments?|regulations?|policymak\w*|legislation|"
            r"social benefi\w*"),
        "Engineering & Design": (
            r"engineer\w*|architect\w*|aircraft|aviation|aerospace|transportation|infrastructure|construction|civil|cad|"
            r"circuit\w*|manufactur\w*|industrial|electri\w*|mechanical|designers?"),
        "Business Operations": (
            r"business|enterprise|corporate|compan(?:y|ies)|professional|occupations?|workplace|office|employment|jobs?|sales|"
            r"retail|marketing|purchas\w*|hiring|commerce|logistics|supply chain|crm|consult\w*|travel|shopping|workflows?|"
            r"work tasks|real.world work|payment\w*"),
        "Office Work": (r"slides?|presentations?|reports?|document creation|e ?mail|correspondence"),
    }),
    8: ("Safety & Security", {
        "Privacy": (
            r"privacy|private (?:data|information)|personal (?:data|information)|pii|data leakage|sensitive (?:information|"
            r"data)"),
        "Cybersecurity": (
            r"cyber\w*|vulnerabilit\w*|ctfs?|capture.the.flag|cve\w*|penetration testing|secure code|software security|"
            r"security (?:issues?|bugs?|flaws?)|malware|network security|exploits?|security testing"),
        "Agent Safety": (
            r"prompt injection\w*|tool.use|tool.calling|misalignment|misaligned|decept\w*|reward hacking|agent\w*|sabotage|"
            r"stealth|hidden goals?|situational awareness|oversight|compliance|mcp"),
        "Fairness & Bias": (r"fair\w*|bias\w*|stereotyp\w*|discriminat\w*|prejudice"),
        "Content Safety": (
            r"refus\w*|unsafe|harm\w*|toxic\w*|hate\w*|forbidden|illicit|over.refus\w*|dangerous|violent|hazardous|offensive|"
            r"abuse|content moderation|ethic\w*|safety evaluation|morals?"),
        "Adversarial Robustness": (r"attack\w*|adversarial|jailbr\w*|robust\w*|manipulat\w*|jailbroken|inject\w*"),
        "Reliability": (
            r"reliab\w*|trust\w*|confidence|calibrat\w*|honest\w*|unreliable|truth\w*|hallucinat\w*|consisten\w*|uncertainty|"
            r"faithful\w*|sycophan\w*"),
    }),
    9: ("Multimodal", {
        "Content Generation": (
            r"text.to.(?:image|video|audio|music)|(?:image|video|audio|music|speech) (?:synthesis|generation|editing)|"
            r"(?:generate|edit) (?:\w+ ){0,2}(?:images?|videos?|music|speech|audio)"),
        "Audio & Speech": (r"audio|speech|acoustic\w*|spoken|sounds?|voices?|music\w*|listening|asr"),
        "Documents & Charts": (
            r"documents?|charts?|tables?|ocr|text recognition|infographics?|diagrams?|figures?|pdfs?|handwrit\w*|scanned|"
            r"typograph\w*"),
        "Spatial Understanding": (
            r"spatial|3d|three.dimensional|grounding|3 d|geometry|depth|object (?:location|position)|navigation|"
            r"pose estimation|orientation"),
        "Video": (r"videos?|temporal|clips?|movies?|frames?|action recognition|motion|dynamic scenes?"),
        "Images": (r"images?|photos?|visual\w*|segmentation|pictures?|objects?|scenes?|vision|vqa|photograph\w*|pixels?|caption\w*"),
        "Multimodal Reasoning": (
            r"multimodal (?:reasoning|science|question\w*|understanding)|multimodal .{0,25}questions?|cross.modal|"
            r"multimodal models?|vision.language"),
    }),
    10: ("Games & Embodied", {
        "Autonomous Driving": (r"driving(?! labs?)|autonomous.vehicles?|traffic|drivers?|roads?|cars?"),
        "Navigation": (r"navigat\w*|wayfinding|route\w*|drones?|aerial|uav\w*|path planning|locali[sz]ation"),
        "Robotics": (r"robot\w*|manipulation|grasp\w*|humanoids?|locomotion|dexter\w*|vla|tabletop|pick.and.place"),
        "Games": (
            r"games?|gaming|gameplay|minecraft|rpg|chess|poker|combat|tetris|football|go players?|dungeons?|atari|puzzles?|"
            r"turn.based|play\w*|sports?"),
        "Simulation": (r"simulat\w*|reinforcement learning|marl|rl|physics|physical systems?|dynamics|virtual worlds?|control tasks?"),
        "Embodied Interaction": (r"embodied|embodiment|household|interact\w*|physical environments?|real.world environments?"),
    }),
    11: ("Language & Communication", {
        "Linguistics": (
            r"grammatical\w*|linguistic (?:knowledge|phenomena|acceptability)|topic classification|sentiment analysis|"
            r"morphosyntax|syntactic\w*|word sense|coreference resolution|minimal pairs"),
        "Translation": (
            r"machine translation|translation quality|translate (?:sentences?|texts?|passages?|between|from)|translation (?:of|"
            r"between|across|into) (?:low.resource )?languages?"),
        "Dialogue": (r"conversational quality|multi.turn (?:dialogues?|conversations?|interactions?)|open.ended dialogue|dialogue state"),
        "Instruction Following": (
            r"instruction following|follow (?:\w+ ){0,6}instructions?|follow .{0,45}(?:formatting|output|compositional|"
            r"fine grained) constraints|satisfy (?:\w+ ){0,4}(?:formatting|output) constraints"),
        "Writing & Editing": (
            r"summari[sz]ation|writ(?:e|ing) (?:\w+ ){0,3}(?:stories|essays|poems|fiction|prose)|creative writing|"
            r"high.quality writing|text (?:rewriting|editing|simplification)|proofreading|style transfer"),
        "Reading Comprehension": (
            r"reading comprehension|natural language understanding tasks|natural language inference|textual entailment|"
            r"passage comprehension|final word"),
    }),
}

AREAS = {n: (name, list(subs)) for n, (name, subs) in _DOMAINS.items()}
_CUES = {n: [(key, re.compile(rf"\b(?:{pattern})\b", re.I))
             for key, pattern in subs.items() if pattern]
         for n, (_, subs) in _DOMAINS.items()}


def prompt() -> str:
    return "\n".join(f"{n}. {name}: " + ", ".join(f'"{s}"' for s in subs)
                     for n, (name, subs) in AREAS.items())


def _match(area, text):
    return next((key for key, pattern in _CUES[area] if pattern.search(text)), None)


def _classify(area, sub, problem, highlight):
    text = re.sub(r"[^a-z0-9]+", " ", problem.lower())
    # Only split an existing category when the task clearly names the narrower goal.
    if sub and sub != "Other":
        if sub == "Computer Use & GUI" and not re.search(r"\b(desktop|mobile|android)\b", text):
            if _match(area, text) == "Browser Use":
                return area, "Browser Use"
        if sub == "Repo issue/test" and _match(area, text) == "Testing & QA":
            return area, "Testing & QA"
        return area, sub

    # The application can be incidental to the skill, or vice versa.
    if area in (1, 5) and re.search(r"\b(simulated company|workplace tasks|office workflows)\b", text):
        return 7, "Business Operations"
    if area == 5 and "customer service" in text and "simulated user" in text:
        return 7, "Customer Service"
    if area == 4 and re.search(r"\bwrite (code|programs) .*scientific", text):
        return 4, "Scientific Computing"
    if area == 2 and "academic questions" in text and "subjects" in text:
        return 3, "General Knowledge"

    goal, _, examples = text.partition(" such as ")
    label = _match(area, goal)
    if area in (2, 3, 7) and label in (None, "General Knowledge", "General Reasoning", "Logical Reasoning", "Information Retrieval"):
        if language := _match(11, text):
            return 11, language
    return area, label or _match(area, examples) or _match(area, highlight) or sub


def apply(benchmarks, profiles):
    """Prefer the full read, then the screen. Only pre-expansion records need text cues."""
    for b in benchmarks:
        profile = profiles.get(b["id"], {})
        if "area" in profile:
            if profile["area"] in AREAS:
                b.pop("sub_inferred", None)
                b.update(area=profile["area"], sub=profile.get("sub"), domain_source="profile")
            continue
        area, sub = b.get("area"), b.get("sub")
        if b.get("screen_prompt") or area not in AREAS:
            continue
        problem = profile.get("problem") or (b.get("summary") or "")[:240]
        new_area, label = _classify(area, sub, problem, profile.get("highlight") or "")
        if (new_area, label) != (area, sub):
            b.update(area=new_area, sub=label, sub_inferred=True)
