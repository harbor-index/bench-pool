"""Catalog labels and the text cues used to fill gaps in earlier screens."""

import re

# Area numbers and English subdomain names are part of saved Index links.
# Within each area, narrow cues precede general ones.
_DOMAINS = {
    1: ("Software Engineering", "软件工程", {
        "Performance Engineering": ("性能优化",
            r"performance engineering|speed up|speedups?|runtime (?:speed|performance)|latency|throughput|kernels?|cuda|"
            r"gpu (?:code|programming)|code optimi[sz]ation|optimi[sz]\w* (?:\w+ ){0,2}(?:code|programs?|kernels?|performance|"
            r"memory)"),
        "Systems & Infrastructure": ("系统与基础设施",
            r"cloud.native|root cause|production (?:incidents?|failures?)|system administration|observability|telemetry|"
            r"tracing|service failures?|servers?|networking|operating systems?|kernel drivers?|distributed systems?|kubernetes|"
            r"infrastructure|deployment|containeri[sz]\w*|devops"),
        "Testing & QA": ("软件测试",
            r"software testing|test (?:generation|automation)|(?:generate|write|construct) (?:\w+ ){0,3}tests?|fuzz\w*|"
            r"(?:discover|report|detect|find) (?!and fix)(?:\w+ ){0,3}bugs?"),
        "Code Understanding": ("代码理解",
            r"code (?:understanding|reasoning|search|retrieval|summari[sz]ation)|understand\w* (?:source )?code|"
            r"program comprehension|reverse engineering|program analysis|predict\w* .{0,20}output|codebase understanding"),
        "Repo issue/test": ("代码库修复与维护",
            r"bugs?|program repair|patch(?:es|ing)?|pull requests?|github issues?|code review|refactor\w*|repositor(?:y|ies)|"
            r"codebases?|git|version control|merg\w* conflicts?|regressions?|software maintenance|migrat\w*"),
        "Build & Tooling": ("构建与开发工具",
            r"compil\w*|build systems?|binaries|binary|toolchains?|debuggers?|dependency management|cli|command line|editors?|"
            r"vim|build errors?"),
        "Competitive/function": ("算法与函数编程",
            r"competitive programming|algorithm\w*|function.level|coding problems?|programming (?:problems?|contests?)"),
        "Software Development": ("软件开发",
            r"code|coding|websites?|webpages?|web (?:apps?|development)|html|front.end|applications?|software (?:tasks?|"
            r"development|engineering)|game development|implement\w*|programming|scripts?|apps?|build .{0,18}(?:system|product)"),
        "Other": ("其他", ""),
    }),
    2: ("Mathematics & Reasoning", "数学与推理", {
        "Formal Proofs": ("形式化证明", r"theorem prov\w*|proofs?|prov(?:e|ing) theorems?|lean ?4?|isabelle|rocq"),
        "Optimization": ("优化问题", r"optimi[sz]ation|linear programming|operations research|scheduling"),
        "Planning": ("规划", r"planning|plans?|action sequences?"),
        "Puzzles": ("谜题", r"puzzles?|riddles?|sudoku|grid transformations?|arc.agi|brain ?teasers?"),
        "Mathematics": ("数学",
            r"math\w*|arithmetic|algebra\w*|geometr\w*|olympiad\w*|calculus|numerical|number theory|combinatorics|statistics|"
            r"probability|quantitative reasoning|counting|numeric\w* reasoning"),
        "Commonsense & Social Reasoning": ("常识与社会推理",
            r"common ?sense|social|theory of mind|physical reasoning|everyday|intentions?|beliefs?|emotions?"),
        "Logical Reasoning": ("逻辑推理",
            r"logic\w*|deduct\w*|induct\w*|causal\w*|counterfactual\w*|symbolic|abstract reasoning|inference|"
            r"relational reasoning|spatial reasoning|constraints?|boolean|deduce|state tracking|reasoning chains?|"
            r"reasoning tasks?|multi.step reasoning|grounded reasoning"),
        "General Reasoning": ("综合推理", r"reasoning|academic questions|multiple.choice|chain of thought|solving problems|abductive"),
    }),
    3: ("Knowledge & Long Context", "知识与长上下文", {
        "Deep Research": ("深度研究", r"deep research|research agents?|research reports?|multi.source synthesis|research questions?"),
        "Web Search": ("网络搜索", r"web (?:search|browsing|agent\w*)|internet|open web|brows\w*|search engines?|online search"),
        "Memory": ("记忆",
            r"memor(?:y|ies)|multi.session|personali[sz]\w*|remember\w*|retention|long.term|prior sessions?|"
            r"interaction histor\w*|recall information"),
        "Fact Checking": ("事实核查",
            r"fact.check\w*|factuality|factual (?:errors?|accuracy)|hallucinat\w*|misinformation|verify claims?|truthful\w*|"
            r"veracity"),
        "Long Context": ("长上下文",
            r"long.contexts?|long (?:documents?|texts?|inputs?|sequences?|conversations?|videos?|sessions?|horizon)|"
            r"context window|needle|[0-9]+k tokens?|book.length"),
        "Information Retrieval": ("信息检索", r"retriev\w*|rag|information seeking|search\w*|evidence|multi.hop|rank\w*|embedding\w*"),
        "General Knowledge": ("通识知识",
            r"knowledge|exams?|examination\w*|trivia|academic|subjects?|mmlu|multiple.choice|question answering|questions?|qa|"
            r"wikipedia"),
        "Forecasting": ("预测", r"forecast\w*|future (?:predict\w*|events?)"),
    }),
    4: ("Scientific Research", "科学研究", {
        "Research Reproduction": ("科研复现", r"replicat\w*|reproduc\w* (?:\w+ ){0,3}(?:papers?|research|results?|experiments?)|reproducibility"),
        "AI R&D & Self-Improvement": ("AI 研发与自我改进",
            r"machine learning|ml (?:research|engineering)|ai research|self.improvement|llm training|neural networks?|"
            r"model training|transformer\w*|mechanistic interpretability"),
        "Materials Science": ("材料科学", r"materials?|crystal\w*|alloys?"),
        "Life Sciences": ("生命科学",
            r"biolog\w*|proteins?|genom\w*|bioinformatics|genes?|genetic\w*|dna|rna|cells?|drug\w*|biomed\w*|biochem\w*|"
            r"neuroscience"),
        "Chemistry": ("化学", r"chemi\w*|molecul\w*|compounds?|reactions?|synthesis|spectra\w*"),
        "Physics": ("物理", r"physic\w*|quantum|astrophysic\w*|astronom\w*|cosmolog\w*|mechanics|condensed matter|thermodynamics"),
        "Earth & Environment": ("地球与环境",
            r"earth|climate|weather|geolog\w*|atmospher\w*|ocean\w*|ecolog\w*|environmental|geoscience\w*|hydrolog\w*|"
            r"remote sensing|flood\w*|geospatial"),
        "Scientific Computing": ("科学计算",
            r"numerical|simulation\w*|equations?|pdes?|scientific (?:computing|code)|computational|write (?:code|programs?)|"
            r"scientific data|controllers?|circuits?"),
        "Research Methods": ("研究方法",
            r"experiments?|laboratory|lab|literature|research|scientific|hypothes\w*|papers?|scientists?|protocols?|peer review"),
    }),
    5: ("Agents, Tools & Systems", "智能体、工具与系统", {
        "Multi-Agent Collaboration": ("多智能体协作",
            r"multi.agent|multiple agents|teams? of agents|cooperat\w*|coordination|collaborat\w*|negotiat\w*"),
        "Browser Use": ("浏览器操作", r"web (?:agents?|browsers?|navigation|tasks?)|websites?|web pages?|browsers?|web automation"),
        "Computer Use & GUI": ("计算机与图形界面操作", r"computer use|desktop|gui|user interfaces?|android|mobile|screenshots?|smartphones?|touchscreen"),
        "Terminal Use": ("终端操作", r"terminal\w*|shell|command.line|bash|linux"),
        "API & Tool Use": ("API 与工具调用", r"apis?|tools?|mcp|function call\w*|model context protocol|function selection|agent skills?"),
        "User Interaction": ("用户交互",
            r"simulated users?|user(?:.s)? (?:preferences?|intents?|requests?|instructions?|constraints)|personali[sz]\w*|"
            r"human feedback|voice agents?|clarif\w*|convers\w*|dialog\w*|customer.service|human.agent"),
        "Workflow Automation": ("工作流自动化",
            r"workflow\w*|automation|business|enterprise|multi.application|applications?|productivity|office|files?|"
            r"software environments?|operational|operations|service tasks?|documents?"),
        "Planning & Execution": ("规划与执行",
            r"plans?|planning|multi.step|long.horizon|sequential|decision.making|memory|reason and act|action sequences?|"
            r"retention|experience|lifelong|itinerar\w*|scheduling"),
    }),
    6: ("Data & Analytics", "数据与分析", {
        "Spreadsheets": ("电子表格", r"spreadsheets?|excel|workbooks?|sheets?"),
        "Data Engineering": ("数据工程",
            r"pipelines?|database (?:administration|management|systems?)|data (?:engineering|clean\w*|quality|transformation|"
            r"integration|wrangling|extraction)|etl|annotation|extract\w*|remediat\w*"),
        "SQL & Databases": ("SQL 与数据库", r"sql|databases?|queries|relational|sparql|postgres\w*|dbt"),
        "Machine Learning": ("机器学习", r"machine learning|classification|predict\w*|train\w* models?|ml|regression"),
        "Statistics & Forecasting": ("统计与预测", r"statistic\w*|time.series|forecast\w*|causal\w*|hypothes\w*|treatment effect\w*"),
        "Business Intelligence": ("商业智能", r"business|dashboards?|bi|enterprise|financial|kpis?"),
        "Data Analysis": ("数据分析",
            r"analys\w*|analyz\w*|analytic\w*|gis|spatial data|visuali[sz]\w*|data.science|tabular|tables?|charts?|"
            r"structured data"),
    }),
    7: ("Professional Domains", "专业领域", {
        "Law": ("法律", r"legal|laws?|lawyers?|attorneys?|judicial|court\w*|litigation|statutes?|juris\w*|regulatory compliance"),
        "Medicine": ("医疗",
            r"medic\w*|clinic\w*|health\w*|oncolog\w*|disease\w*|wellbeing|wearable\w*|patients?|physicians?|doctors?|"
            r"hospitals?|radiolog\w*|diagnos\w*|surg\w*|dent\w*|psychiatr\w*|therap\w*|biomed\w*|radiograph\w*|nurs\w*|"
            r"pharma\w*"),
        "Finance & Economics": ("金融与经济",
            r"financ\w*|economics?|bank\w*|backtest\w*|forex|stablecoin\w*|crypto\w*|monetar\w*|econometric\w*|macroeconom\w*|"
            r"trading|invest\w*|accounting|stocks?|portfolios?|insurance|audit\w*|tax\w*|securities|equity|credit"),
        "Education": ("教育", r"educat\w*|teach\w*|students?|classrooms?|learners?|tutor\w*|school\w*|curricul\w*|pedagog\w*"),
        "Customer Service": ("客户服务", r"customer\w*|service agents?|simulated users?|tickets?|sales|contact cent\w*|help ?desk|call.cent\w*"),
        "Public Administration": ("公共事务",
            r"public (?:policy|policies|administration|services?)|governments?|regulations?|policymak\w*|legislation|"
            r"social benefi\w*"),
        "Engineering & Design": ("工程与设计",
            r"engineer\w*|architect\w*|aircraft|aviation|aerospace|transportation|infrastructure|construction|civil|cad|"
            r"circuit\w*|manufactur\w*|industrial|electri\w*|mechanical|designers?"),
        "Business Operations": ("商业运营",
            r"business|enterprise|corporate|compan(?:y|ies)|professional|occupations?|workplace|office|employment|jobs?|sales|"
            r"retail|marketing|purchas\w*|hiring|commerce|logistics|supply chain|crm|consult\w*|travel|shopping|workflows?|"
            r"work tasks|real.world work|payment\w*"),
        "Office Work": ("办公协作", r"slides?|presentations?|reports?|document creation|e ?mail|correspondence"),
    }),
    8: ("Safety & Security", "安全与可靠性", {
        "Privacy": ("隐私",
            r"privacy|private (?:data|information)|personal (?:data|information)|pii|data leakage|sensitive (?:information|"
            r"data)"),
        "Cybersecurity": ("网络安全",
            r"cyber\w*|vulnerabilit\w*|ctfs?|capture.the.flag|cve\w*|penetration testing|secure code|software security|"
            r"security (?:issues?|bugs?|flaws?)|malware|network security|exploits?|security testing"),
        "Agent Safety": ("智能体安全",
            r"prompt injection\w*|tool.use|tool.calling|misalignment|misaligned|decept\w*|reward hacking|agent\w*|sabotage|"
            r"stealth|hidden goals?|situational awareness|oversight|compliance|mcp"),
        "Fairness & Bias": ("公平与偏见", r"fair\w*|bias\w*|stereotyp\w*|discriminat\w*|prejudice"),
        "Content Safety": ("内容安全",
            r"refus\w*|unsafe|harm\w*|toxic\w*|hate\w*|forbidden|illicit|over.refus\w*|dangerous|violent|hazardous|offensive|"
            r"abuse|content moderation|ethic\w*|safety evaluation|morals?"),
        "Adversarial Robustness": ("对抗鲁棒性", r"attack\w*|adversarial|jailbr\w*|robust\w*|manipulat\w*|jailbroken|inject\w*"),
        "Reliability": ("可靠性",
            r"reliab\w*|trust\w*|confidence|calibrat\w*|honest\w*|unreliable|truth\w*|hallucinat\w*|consisten\w*|uncertainty|"
            r"faithful\w*|sycophan\w*"),
    }),
    9: ("Multimodal", "多模态", {
        "Content Generation": ("内容生成",
            r"text.to.(?:image|video|audio|music)|(?:image|video|audio|music|speech) (?:synthesis|generation|editing)|"
            r"(?:generate|edit) (?:\w+ ){0,2}(?:images?|videos?|music|speech|audio)"),
        "Audio & Speech": ("音频与语音", r"audio|speech|acoustic\w*|spoken|sounds?|voices?|music\w*|listening|asr"),
        "Documents & Charts": ("文档与图表",
            r"documents?|charts?|tables?|ocr|text recognition|infographics?|diagrams?|figures?|pdfs?|handwrit\w*|scanned|"
            r"typograph\w*"),
        "Spatial Understanding": ("空间理解",
            r"spatial|3d|three.dimensional|grounding|3 d|geometry|depth|object (?:location|position)|navigation|"
            r"pose estimation|orientation"),
        "Video": ("视频", r"videos?|temporal|clips?|movies?|frames?|action recognition|motion|dynamic scenes?"),
        "Images": ("图像", r"images?|photos?|visual\w*|segmentation|pictures?|objects?|scenes?|vision|vqa|photograph\w*|pixels?|caption\w*"),
        "Multimodal Reasoning": ("多模态推理",
            r"multimodal (?:reasoning|science|question\w*|understanding)|multimodal .{0,25}questions?|cross.modal|"
            r"multimodal models?|vision.language"),
    }),
    10: ("Games & Embodied", "游戏与具身智能", {
        "Autonomous Driving": ("自动驾驶", r"driving(?! labs?)|autonomous.vehicles?|traffic|drivers?|roads?|cars?"),
        "Navigation": ("导航", r"navigat\w*|wayfinding|route\w*|drones?|aerial|uav\w*|path planning|locali[sz]ation"),
        "Robotics": ("机器人", r"robot\w*|manipulation|grasp\w*|humanoids?|locomotion|dexter\w*|vla|tabletop|pick.and.place"),
        "Games": ("游戏",
            r"games?|gaming|gameplay|minecraft|rpg|chess|poker|combat|tetris|football|go players?|dungeons?|atari|puzzles?|"
            r"turn.based|play\w*|sports?"),
        "Simulation": ("仿真", r"simulat\w*|reinforcement learning|marl|rl|physics|physical systems?|dynamics|virtual worlds?|control tasks?"),
        "Embodied Interaction": ("具身交互", r"embodied|embodiment|household|interact\w*|physical environments?|real.world environments?"),
    }),
    11: ("Language & Communication", "语言与沟通", {
        "Linguistics": ("语言学",
            r"grammatical\w*|linguistic (?:knowledge|phenomena|acceptability)|topic classification|sentiment analysis|"
            r"morphosyntax|syntactic\w*|word sense|coreference resolution|minimal pairs"),
        "Translation": ("翻译",
            r"machine translation|translation quality|translate (?:sentences?|texts?|passages?|between|from)|translation (?:of|"
            r"between|across|into) (?:low.resource )?languages?"),
        "Dialogue": ("对话", r"conversational quality|multi.turn (?:dialogues?|conversations?|interactions?)|open.ended dialogue|dialogue state"),
        "Instruction Following": ("指令遵循",
            r"instruction following|follow (?:\w+ ){0,6}instructions?|follow .{0,45}(?:formatting|output|compositional|"
            r"fine grained) constraints|satisfy (?:\w+ ){0,4}(?:formatting|output) constraints"),
        "Writing & Editing": ("写作与编辑",
            r"summari[sz]ation|writ(?:e|ing) (?:\w+ ){0,3}(?:stories|essays|poems|fiction|prose)|creative writing|"
            r"high.quality writing|text (?:rewriting|editing|simplification)|proofreading|style transfer"),
        "Reading Comprehension": ("阅读理解",
            r"reading comprehension|natural language understanding tasks|natural language inference|textual entailment|"
            r"passage comprehension|final word"),
    }),
}

AREAS = {n: (name, list(subs)) for n, (name, _, subs) in _DOMAINS.items()}
LABELS_ZH = {name: zh for name, zh, _ in _DOMAINS.values()}
LABELS_ZH.update({key: zh for _, _, subs in _DOMAINS.values() for key, (zh, _) in subs.items()})
_CUES = {n: [(key, re.compile(rf"\b(?:{pattern})\b", re.I))
             for key, (_, pattern) in subs.items() if pattern]
         for n, (_, _, subs) in _DOMAINS.items()}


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
