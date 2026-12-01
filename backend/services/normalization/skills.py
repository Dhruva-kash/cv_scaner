"""Skill canonicalisation (requirement 37).

Two jobs:

1. Map surface spellings to one canonical name, so "Java Script", "javascript"
   and "JS" all become "JavaScript" and match a JD asking for JavaScript.
2. Assign a category deterministically. A small local model puts most skills in
   "technical"; the canonical table corrects that without another LLM call.

The original string the CV used is always preserved on the skill row.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Dict, List, Optional, Tuple

from rapidfuzz import fuzz, process

from backend.core.security import strip_html

# canonical name -> (category, aliases)
CANONICAL_SKILLS: Dict[str, Tuple[str, Tuple[str, ...]]] = {
    # Programming languages
    "Python": ("programming_languages", ("python3", "python 3", "py")),
    "JavaScript": ("programming_languages", ("java script", "js", "ecmascript", "es6", "es2015")),
    "TypeScript": ("programming_languages", ("type script", "ts")),
    "Java": ("programming_languages", ("core java", "java se", "java ee", "j2ee")),
    "C#": ("programming_languages", ("c sharp", "csharp", "c-sharp")),
    "C++": ("programming_languages", ("cpp", "c plus plus")),
    "C": ("programming_languages", ()),
    "Go": ("programming_languages", ("golang",)),
    "Rust": ("programming_languages", ()),
    "Ruby": ("programming_languages", ()),
    "PHP": ("programming_languages", ()),
    "Swift": ("programming_languages", ()),
    "Kotlin": ("programming_languages", ()),
    "Scala": ("programming_languages", ()),
    "R": ("programming_languages", ("r language", "r programming")),
    "MATLAB": ("programming_languages", ("mat lab",)),
    "SQL": ("programming_languages", ("structured query language", "ansi sql")),
    "PL/SQL": ("programming_languages", ("plsql",)),
    "T-SQL": ("programming_languages", ("tsql", "transact sql", "transact-sql")),
    "Bash": ("programming_languages", ("shell scripting", "shell", "sh", "zsh")),
    "PowerShell": ("programming_languages", ("power shell",)),
    "VBA": ("programming_languages", ("visual basic for applications", "visual basic")),
    "Perl": ("programming_languages", ()),
    "Dart": ("programming_languages", ()),
    "Objective-C": ("programming_languages", ("objective c", "objc")),
    "HTML": ("programming_languages", ("html5",)),
    "CSS": ("programming_languages", ("css3",)),

    # Frameworks and libraries
    "Django": ("frameworks", ("django rest framework", "drf")),
    "Flask": ("frameworks", ()),
    "FastAPI": ("frameworks", ("fast api",)),
    "React": ("frameworks", ("react.js", "reactjs", "react js")),
    "Angular": ("frameworks", ("angular.js", "angularjs", "angular 2+")),
    "Vue.js": ("frameworks", ("vue", "vuejs", "vue js")),
    "Node.js": ("frameworks", ("node", "nodejs", "node js")),
    "Express.js": ("frameworks", ("express", "expressjs")),
    "Spring Boot": ("frameworks", ("springboot", "spring-boot")),
    "Spring": ("frameworks", ("spring framework", "spring mvc")),
    ".NET": ("frameworks", ("dotnet", "dot net", ".net core", "asp.net", "aspnet", ".net framework")),
    "Next.js": ("frameworks", ("nextjs", "next js")),
    "Laravel": ("frameworks", ()),
    "Rails": ("frameworks", ("ruby on rails", "ror")),
    "TensorFlow": ("frameworks", ("tensor flow",)),
    "PyTorch": ("frameworks", ("py torch", "torch")),
    "scikit-learn": ("frameworks", ("sklearn", "scikit learn", "sci-kit learn")),
    "Pandas": ("frameworks", ()),
    "Matplotlib": ("frameworks", ("mat plot lib",)),
    "Seaborn": ("frameworks", ("sea born",)),
    "Plotly": ("frameworks", ("plot ly",)),
    "Jupyter": ("tools", ("jupyter notebook", "jupyter notebooks", "ipython notebook")),
    "NumPy": ("frameworks", ("numpy", "num py")),
    "Keras": ("frameworks", ()),
    "Hugging Face": ("frameworks", ("huggingface", "transformers")),
    "LangChain": ("frameworks", ("lang chain",)),
    "jQuery": ("frameworks", ("j query",)),
    "Bootstrap": ("frameworks", ()),
    "Tailwind CSS": ("frameworks", ("tailwind", "tailwindcss")),
    "Flutter": ("frameworks", ()),
    "React Native": ("frameworks", ("react-native",)),
    "Apache Spark": ("frameworks", ("spark", "pyspark", "py spark")),
    "Hadoop": ("frameworks", ("apache hadoop",)),
    "Kafka": ("frameworks", ("apache kafka",)),
    "Airflow": ("frameworks", ("apache airflow",)),
    "dbt": ("frameworks", ("data build tool",)),

    # Databases
    "PostgreSQL": ("databases", ("postgres", "postgre sql", "psql")),
    "MySQL": ("databases", ("my sql",)),
    "Microsoft SQL Server": ("databases", ("sql server", "mssql", "ms sql", "ms sql server")),
    "Oracle": ("databases", ("oracle db", "oracle database")),
    "MongoDB": ("databases", ("mongo", "mongo db")),
    "Redis": ("databases", ()),
    "Cassandra": ("databases", ("apache cassandra",)),
    "Elasticsearch": ("databases", ("elastic search", "elk", "elk stack")),
    "Snowflake": ("databases", ()),
    "BigQuery": ("databases", ("google bigquery", "big query")),
    "Redshift": ("databases", ("amazon redshift", "aws redshift")),
    "DynamoDB": ("databases", ("dynamo db",)),
    # A CV wrapping its skills line put "Qdrant" and "DB" on separate lines,
    # and the profile carried both "Qdrant" and "Qdrant DB" as skills.
    "Qdrant": ("databases", ("qdrant db", "qdrant vector database")),
    "SQLite": ("databases", ("sql lite",)),
    "Databricks": ("databases", ("data bricks",)),
    "Neo4j": ("databases", ("neo 4j",)),
    "MariaDB": ("databases", ("maria db",)),

    # Cloud
    "AWS": ("cloud", ("amazon web services", "amazon aws")),
    "Azure": ("cloud", ("microsoft azure", "ms azure")),
    "GCP": ("cloud", ("google cloud", "google cloud platform")),
    "AWS Lambda": ("cloud", ("lambda",)),
    "Amazon S3": ("cloud", ("s3",)),
    "Amazon EC2": ("cloud", ("ec2",)),
    "Amazon RDS": ("cloud", ("rds",)),
    "Azure DevOps": ("cloud", ("vsts", "azure dev ops")),
    "Cloudflare": ("cloud", ("cloud flare",)),
    "Heroku": ("cloud", ()),
    "OpenShift": ("cloud", ("open shift", "red hat openshift")),

    # Tools and platforms
    "Docker": ("tools", ()),
    "Kubernetes": ("tools", ("k8s", "kubernetes (k8s)")),
    "Git": ("tools", ("github", "gitlab", "bitbucket", "git hub")),
    "Jenkins": ("tools", ()),
    "Terraform": ("tools", ("hashicorp terraform",)),
    "Ansible": ("tools", ()),
    "Jira": ("tools", ("atlassian jira",)),
    "Confluence": ("tools", ()),
    "Tableau": ("tools", ()),
    "Power BI": ("tools", ("powerbi", "microsoft power bi")),
    "Looker": ("tools", ()),
    "Excel": ("tools", ("microsoft excel", "ms excel", "advanced excel")),
    "SAP": ("tools", ()),
    "Salesforce": ("tools", ("sfdc", "sales force")),
    "Figma": ("tools", ()),
    "Adobe Photoshop": ("tools", ("photoshop",)),
    "Postman": ("tools", ()),
    "Grafana": ("tools", ()),
    "Prometheus": ("tools", ()),
    "Datadog": ("tools", ("data dog",)),
    "Splunk": ("tools", ()),
    "ServiceNow": ("tools", ("service now",)),
    "Selenium": ("tools", ()),
    "Linux": ("tools", ("unix", "ubuntu", "rhel", "centos")),
    "GitHub Actions": ("tools", ("github-actions",)),
    "Snowflake SnowSQL": ("tools", ("snowsql",)),
    "SAP HANA": ("tools", ("hana",)),
    "QuickBooks": ("tools", ("quick books",)),
    "Workday": ("tools", ("work day",)),
    "HubSpot": ("tools", ("hub spot",)),

    # Technical practices
    "CI/CD": ("technical", ("ci cd", "cicd", "continuous integration", "continuous delivery", "continuous deployment")),
    "REST API": ("technical", ("rest", "restful api", "rest apis", "restful apis", "api development")),
    "GraphQL": ("technical", ("graph ql",)),
    "Microservices": ("technical", ("micro services", "microservice architecture")),
    "Machine Learning": ("technical", ("ml", "machine-learning")),
    "Deep Learning": ("technical", ("deep-learning", "dl", "neural networks")),
    "Natural Language Processing": ("technical", ("nlp",)),
    "Computer Vision": ("technical", ("cv - computer vision", "image processing")),
    "Data Engineering": ("technical", ("data pipelines", "etl", "elt", "etl pipelines")),
    "Data Analysis": ("technical", ("data analytics", "analytics")),
    "Data Modelling": ("technical", ("data modeling", "dimensional modelling", "dimensional modeling")),
    "DevOps": ("technical", ("dev ops",)),
    "Agile": ("technical", ("agile methodology", "agile methodologies")),
    "Scrum": ("technical", ("scrum methodology",)),
    "Test Automation": ("technical", ("automated testing", "automation testing", "qa automation")),
    "Unit Testing": ("technical", ("unit tests", "pytest", "junit")),
    "System Design": ("technical", ("software architecture", "solution architecture")),
    "Cybersecurity": ("technical", ("cyber security", "information security", "infosec", "security")),
    "Penetration Testing": ("technical", ("pen testing", "pentesting", "ethical hacking")),
    "Business Intelligence": ("technical", ("bi", "bi reporting")),
    "Statistical Analysis": ("technical", ("statistics", "statistical modelling", "statistical modeling")),
    "A/B Testing": ("technical", ("ab testing", "split testing")),

    # Domain and business
    "Financial Modelling": ("domain", ("financial modeling", "financial models")),
    "Risk Management": ("domain", ("risk analysis", "risk assessment")),
    "Fintech": ("domain", ("financial technology",)),
    "Payments": ("domain", ("payment processing", "payment systems")),
    "Regulatory Compliance": ("domain", ("compliance", "kyc", "aml", "anti money laundering")),
    "Digital Marketing": ("domain", ("online marketing",)),
    "SEO": ("domain", ("search engine optimisation", "search engine optimization")),
    "Supply Chain": ("domain", ("supply chain management", "logistics")),
    "Payroll": ("domain", ("payroll processing",)),
    "Recruitment": ("domain", ("talent acquisition", "hiring", "sourcing")),
    "Clinical Trials": ("domain", ("clinical research",)),
    "Product Management": ("domain", ("product ownership", "product owner")),
    "Project Management": ("domain", ("programme management", "program management", "pmo")),
    "Business Analysis": ("domain", ("requirements gathering", "business analyst")),
    "Account Management": ("domain", ("client management", "key account management")),
    "B2B Sales": ("domain", ("enterprise sales", "b2b selling")),
    "Customer Success": ("domain", ("customer retention",)),
    "Healthcare": ("domain", ("health care", "healthtech")),
    "E-commerce": ("domain", ("ecommerce", "e commerce", "retail technology")),
    "Insurance": ("domain", ("insurtech",)),
    "Manufacturing": ("domain", ("production engineering",)),
    "Telecommunications": ("domain", ("telecom", "telecoms")),

    # Engineering, design and business software. Named products, so they belong
    # with the other tools rather than in the "technical" catch-all.
    "PowerApps": ("tools", ("power apps", "microsoft powerapps", "ms powerapps")),
    "Power Automate": ("tools", ("power-automate", "microsoft flow", "ms flow")),
    "Power Query": ("tools", ("powerquery",)),
    "RStudio": ("tools", ("r studio",)),
    "SharePoint": ("tools", ("share point", "microsoft sharepoint")),
    "Microsoft Teams": ("tools", ("ms teams",)),
    "Microsoft Outlook": ("tools", ("outlook", "ms outlook")),
    "Microsoft PowerPoint": ("tools", ("powerpoint", "ms powerpoint", "power point")),
    "Microsoft Word": ("tools", ("ms word", "microsoft office word")),
    "Microsoft Office": ("tools", ("ms office", "office 365", "microsoft 365", "office suite")),
    "Microsoft Visio": ("tools", ("visio",)),
    "Microsoft Project": ("tools", ("ms project", "msproject")),
    "Microsoft Access": ("tools", ("ms access",)),
    "Google Workspace": ("tools", ("g suite", "gsuite", "google sheets", "google docs")),
    "Miro": ("tools", ()),
    "Notion": ("tools", ()),
    "Slack": ("tools", ()),
    "Trello": ("tools", ()),
    "Asana": ("tools", ()),
    "Monday.com": ("tools", ("monday com",)),
    "Smartsheet": ("tools", ("smart sheet",)),
    "Canva": ("tools", ()),
    "Adobe Illustrator": ("tools", ("illustrator",)),
    "Adobe InDesign": ("tools", ("indesign",)),
    "Adobe Premiere Pro": ("tools", ("premiere pro", "adobe premiere")),
    "Adobe After Effects": ("tools", ("after effects",)),
    "AutoCAD": ("tools", ("auto cad",)),
    "SolidWorks": ("tools", ("solid works",)),
    "CATIA": ("tools", ()),
    "Siemens NX": ("tools", ("nx cad", "unigraphics")),
    "Teamcenter": ("tools", ("siemens teamcenter", "team center")),
    "Autodesk Inventor": ("tools", ("inventor",)),
    "Autodesk Revit": ("tools", ("revit",)),
    "Tekla": ("tools", ("tekla structures",)),
    "ANSYS": ("tools", ()),
    "Simulink": ("tools", ()),
    "LabVIEW": ("tools", ("lab view",)),
    "Minitab": ("tools", ("mini tab",)),
    "SPSS": ("tools", ("ibm spss",)),
    "Stata": ("tools", ()),
    "SAS": ("tools", ("sas software",)),
    "Alteryx": ("tools", ()),
    "Qlik Sense": ("tools", ("qlik", "qlikview", "qlik view")),
    "Google Analytics": ("tools", ("ga4", "google analytics 4")),
    "Google Ads": ("tools", ("adwords", "google adwords")),
    "Mailchimp": ("tools", ("mail chimp",)),
    "Zendesk": ("tools", ("zen desk",)),
    "Shopify": ("tools", ()),
    "WordPress": ("tools", ("word press",)),
    "Stripe": ("tools", ()),
    "Xero": ("tools", ()),
    "SAP S/4HANA": ("tools", ("s4hana", "s/4 hana", "sap s4", "sap erp")),
    "Microsoft Dynamics 365": ("tools", ("dynamics 365", "ms dynamics", "dynamics crm")),
    "Oracle NetSuite": ("tools", ("netsuite",)),
    "Odoo": ("tools", ()),
    "Visma": ("tools", ()),
    "Tripletex": ("tools", ()),
    "Sage": ("tools", ("sage 50", "sage 200")),
    "MATLAB Toolboxes": ("tools", ("matlab toolbox",)),

    # Technical practices outside software engineering. Engineers and analysts
    # list these as skills and they are technical, not business expertise.
    "Data Visualisation": ("technical", ("data visualization", "dashboarding", "dashboards")),
    "Web Development": ("technical", ("web dev", "website development")),
    "Frontend Development": ("technical", ("front-end development", "front end development")),
    "Backend Development": ("technical", ("back-end development", "back end development")),
    "Full-stack Development": ("technical", ("full stack development", "fullstack")),
    "Mobile Development": ("technical", ("mobile app development", "app development")),
    "Cloud Architecture": ("technical", ("cloud design", "cloud infrastructure")),
    "System Administration": ("technical", ("sysadmin", "server administration")),
    "Network Administration": ("technical", ("networking", "network engineering")),
    "IT Support": ("technical", ("helpdesk", "help desk", "technical support", "1st line support")),
    "Database Administration": ("technical", ("dba",)),
    "Data Warehousing": ("technical", ("data warehouse", "data lake")),
    "Data Governance": ("technical", ("data quality management",)),
    "Data Cleaning": ("technical", ("data cleansing", "data wrangling", "data preparation")),
    "Big Data": ("technical", ("big-data",)),
    "MLOps": ("technical", ("ml ops", "model deployment")),
    "Generative AI": ("technical", ("gen ai", "genai", "large language models", "llms", "llm")),
    "Prompt Engineering": ("technical", ("prompting",)),
    "Robotics": ("technical", ("robotics engineering",)),
    "PLC Programming": ("technical", ("plc", "siemens tia portal", "tia portal")),
    "SCADA": ("technical", ()),
    "Embedded Systems": ("technical", ("embedded development", "firmware")),
    "CAD": ("technical", ("computer aided design", "computer-aided design")),
    "3D Modelling": ("technical", ("3d modeling", "3d design")),
    "Finite Element Analysis": ("technical", ("fea", "finite element method")),
    "Computational Fluid Dynamics": ("technical", ("cfd",)),
    "GIS": ("technical", ("geographic information systems", "arcgis", "qgis")),
    "Technical Drawing": ("technical", ("technical drawings", "drafting", "2d drafting")),
    "Product Lifecycle Management": ("technical", ("plm", "plm systems")),
    "CNC Machining": ("technical", ("cnc", "cam programming")),
    "Mechanical Design": ("technical", ("mechanical engineering design",)),
    "Electrical Design": ("technical", ("electrical engineering design",)),
    "Structural Analysis": ("technical", ("structural engineering analysis",)),
    "Laboratory Techniques": ("technical", ("lab work", "laboratory work", "wet lab")),
    "Forecasting Models": ("technical", ("demand forecasting models", "time series forecasting")),
    "Excel Modelling": ("technical", ("excel modeling", "spreadsheet modelling", "spreadsheet modeling")),

    # Business and sector expertise. These are non-technical: what the person
    # knows about an industry or a business function, not a technology.
    "Market Research": ("domain", ("market analysis", "market studies", "competitor analysis")),
    "Market Entry": ("domain", ("market entry strategy", "market expansion", "internationalisation",
                                "internationalization", "go-to-market", "go to market")),
    "Business Development": ("domain", ("bizdev", "new business development")),
    "Sales": ("domain", ("selling", "sales execution")),
    "Sales Strategy": ("domain", ("sales planning",)),
    "Marketing": ("domain", ("marketing work",)),
    "Marketing Strategy": ("domain", ("marketing planning",)),
    "Brand Management": ("domain", ("branding",)),
    "Content Marketing": ("domain", ("content creation", "copywriting")),
    "Social Media Marketing": ("domain", ("social media management", "social media")),
    "Email Marketing": ("domain", ("newsletter marketing",)),
    "Public Relations": ("domain", ("pr", "media relations")),
    "Event Management": ("domain", ("event planning", "events")),
    "Procurement": ("domain", ("purchasing", "buying")),
    "Sourcing Strategy": ("domain", ("strategic sourcing", "supplier sourcing")),
    "Supplier Management": ("domain", ("vendor management", "supplier relations")),
    "Category Management": ("domain", ()),
    "Inventory Management": ("domain", ("stock management", "stock control")),
    "Demand Planning": ("domain", ("demand management",)),
    "Production Planning": ("domain", ("production scheduling",)),
    "Warehouse Management": ("domain", ("warehousing",)),
    "Trade Compliance": ("domain", ("customs", "customs compliance", "export control", "incoterms")),
    "Freight Forwarding": ("domain", ("shipping logistics", "transport planning")),
    "Lean": ("domain", ("lean manufacturing", "lean production", "5s", "kaizen")),
    "Six Sigma": ("domain", ("lean six sigma", "dmaic")),
    "Continuous Improvement": ("domain", ("process improvement", "operational excellence")),
    "Quality Management": ("domain", ("quality assurance", "qa", "quality control", "iso 9001")),
    "Health and Safety": ("domain", ("hse", "ehs", "occupational health and safety", "hms")),
    "Sustainability": ("domain", ("esg", "esg reporting", "circular economy", "csr")),
    "Financial Analysis": ("domain", ("financial analytics", "fp&a")),
    "Financial Reporting": ("domain", ("ifrs", "gaap", "month-end closing", "year-end closing")),
    "Accounting": ("domain", ("bookkeeping", "ledger accounting")),
    "Auditing": ("domain", ("internal audit", "external audit")),
    "Taxation": ("domain", ("tax compliance", "vat", "tax reporting")),
    "Budgeting": ("domain", ("budget planning", "budget management")),
    "Cost Control": ("domain", ("cost management", "cost analysis")),
    "Controlling": ("domain", ("business controlling", "management accounting")),
    "Treasury": ("domain", ("cash management", "liquidity management")),
    "Investment Analysis": ("domain", ("equity research", "investment research")),
    "Valuation": ("domain", ("dcf", "company valuation")),
    "Due Diligence": ("domain", ()),
    "Mergers and Acquisitions": ("domain", ("m&a",)),
    "Private Equity": ("domain", ()),
    "Venture Capital": ("domain", ("vc",)),
    "Credit Analysis": ("domain", ("credit risk",)),
    "Portfolio Management": ("domain", ("asset management",)),
    "Contract Management": ("domain", ("contract negotiation", "contract administration")),
    "Tender Management": ("domain", ("bid management", "tendering", "proposal management", "rfp")),
    "Change Management": ("domain", ("organisational change", "organizational change")),
    "Process Mapping": ("domain", ("process design", "process documentation")),
    "Operations Management": ("domain", ("operations", "operational management")),
    "Customer Relationship Management": ("domain", ("crm processes",)),
    "Customer Service": ("domain", ("customer support", "client service", "customer care")),
    "Sales Operations": ("domain", ("sales support", "order management")),
    "Retail Operations": ("domain", ("store management", "retail management")),
    "Hospitality": ("domain", ("hotel operations", "food and beverage")),
    "Tourism": ("domain", ("travel industry",)),
    "Real Estate": ("domain", ("property management",)),
    "Construction Management": ("domain", ("site management", "site supervision")),
    "Facility Management": ("domain", ("facilities management",)),
    "Energy Markets": ("domain", ("power markets", "electricity markets")),
    "Oil and Gas": ("domain", ("petroleum industry", "upstream", "offshore")),
    "Renewable Energy": ("domain", ("wind power", "solar power", "green energy")),
    "Maritime": ("domain", ("shipping industry", "marine operations")),
    "Aviation": ("domain", ("airline industry",)),
    "Automotive": ("domain", ("car industry",)),
    "Pharmaceuticals": ("domain", ("pharma", "drug development")),
    "Medical Devices": ("domain", ("medtech",)),
    "Biotechnology": ("domain", ("biotech", "life sciences")),
    "Nursing": ("domain", ("patient care",)),
    "Teaching": ("domain", ("lecturing", "tutoring", "instruction")),
    "Curriculum Development": ("domain", ("course design",)),
    "Social Work": ("domain", ("case work",)),
    "Journalism": ("domain", ("reporting and writing", "editorial work")),
    "Translation": ("domain", ("interpreting", "localisation", "localization")),
    "Legal Advice": ("domain", ("legal counsel", "legal advisory")),
    "Litigation": ("domain", ("dispute resolution",)),
    "Intellectual Property": ("domain", ("ip law", "patents")),
    "Data Protection": ("domain", ("gdpr", "privacy compliance")),
    "Human Resources": ("domain", ("hr", "hr administration", "people operations")),
    "Talent Development": ("domain", ("learning and development", "l&d", "training delivery")),
    "Performance Management": ("domain", ("appraisals",)),
    "Employer Branding": ("domain", ()),
    "Compensation and Benefits": ("domain", ("comp and ben", "reward management")),
    "Workforce Planning": ("domain", ("resource planning", "capacity planning")),

    # Soft skills
    "Leadership": ("soft_skills", ("team leadership", "people leadership")),
    "Communication": ("soft_skills", ("communication skills", "verbal communication")),
    "Stakeholder Management": ("soft_skills", ("stakeholder engagement",)),
    "Mentoring": ("soft_skills", ("coaching", "mentorship")),
    "Problem Solving": ("soft_skills", ("problem-solving", "analytical thinking")),
    "Teamwork": ("soft_skills", ("collaboration", "team player")),
    "Time Management": ("soft_skills", ("organisation", "organization")),
    "Negotiation": ("soft_skills", ()),
    "Presentation": ("soft_skills", ("public speaking", "presentation skills")),
    "Adaptability": ("soft_skills", ("flexibility",)),
    "Critical Thinking": ("soft_skills", ("critical thought",)),
    "Attention to Detail": ("soft_skills", ("detail oriented", "detail-oriented", "accuracy")),
    "Decision Making": ("soft_skills", ("decision-making",)),
    "Conflict Resolution": ("soft_skills", ("conflict management",)),
    "Emotional Intelligence": ("soft_skills", ("eq",)),
    "Active Listening": ("soft_skills", ("listening skills",)),
    "Empathy": ("soft_skills", ()),
    "Creativity": ("soft_skills", ("creative thinking", "innovative thinking")),
    "Initiative": ("soft_skills", ("proactive", "proactivity", "self-starter", "self starter")),
    "Self-motivation": ("soft_skills", ("self motivated", "self-motivated", "motivation")),
    "Work Ethic": ("soft_skills", ("hard working", "hard-working", "diligence")),
    "Resilience": ("soft_skills", ("stress management", "works well under pressure")),
    "Multitasking": ("soft_skills", ("multi-tasking",)),
    "Prioritisation": ("soft_skills", ("prioritization", "prioritising", "prioritizing")),
    "Cross-cultural Communication": ("soft_skills", ("intercultural communication", "cross cultural",
                                                    "intercultural competence", "cultural awareness")),
    "Customer Focus": ("soft_skills", ("client focus", "customer orientation", "service minded")),
    "Networking": ("soft_skills", ("relationship building", "relationship management")),
    "Facilitation": ("soft_skills", ("workshop facilitation", "moderating")),
    "Delegation": ("soft_skills", ()),
    "Storytelling": ("soft_skills", ("narrative skills",)),
    "Persuasion": ("soft_skills", ("influencing", "influencing skills")),
    "Teamwork in Diverse Teams": ("soft_skills", ("cross-functional collaboration",
                                                 "cross functional teamwork")),
    "Independence": ("soft_skills", ("works independently", "autonomy", "self-reliance")),
    "Continuous Learning": ("soft_skills", ("willingness to learn", "growth mindset", "curiosity",
                                           "eager to learn", "fast learner", "quick learner")),
    "Reliability": ("soft_skills", ("dependability", "punctuality")),
    "Organisational Skills": ("soft_skills", ("organizational skills", "well organised",
                                             "well organized", "planning skills")),
    "Interpersonal Skills": ("soft_skills", ("people skills", "social skills")),

    # Spoken languages
    "English": ("languages", ()),
    "German": ("languages", ("deutsch",)),
    "French": ("languages", ("francais", "français")),
    "Spanish": ("languages", ("espanol", "español")),
    "Mandarin": ("languages", ("chinese", "mandarin chinese")),
    "Hindi": ("languages", ()),
    "Arabic": ("languages", ()),
    "Portuguese": ("languages", ()),
    "Swedish": ("languages", ("svenska",)),
    "Norwegian": ("languages", ("norsk",)),
    "Danish": ("languages", ("dansk",)),
    "Dutch": ("languages", ("nederlands",)),
    "Italian": ("languages", ("italiano",)),
    "Polish": ("languages", ("polski",)),
    "Japanese": ("languages", ()),
    "Russian": ("languages", ()),
    "Finnish": ("languages", ("suomi",)),
    "Icelandic": ("languages", ("islenska",)),
    "Greek": ("languages", ()),
    "Turkish": ("languages", ()),
    "Ukrainian": ("languages", ()),
    "Romanian": ("languages", ()),
    "Czech": ("languages", ()),
    "Slovak": ("languages", ()),
    "Hungarian": ("languages", ("magyar",)),
    "Bulgarian": ("languages", ()),
    "Croatian": ("languages", ()),
    "Serbian": ("languages", ()),
    "Bosnian": ("languages", ()),
    "Slovenian": ("languages", ()),
    "Albanian": ("languages", ()),
    "Macedonian": ("languages", ()),
    "Lithuanian": ("languages", ()),
    "Latvian": ("languages", ()),
    "Estonian": ("languages", ()),
    "Hebrew": ("languages", ()),
    "Persian": ("languages", ("farsi",)),
    "Kurdish": ("languages", ("sorani", "kurmanji")),
    "Pashto": ("languages", ()),
    "Urdu": ("languages", ()),
    "Bengali": ("languages", ("bangla",)),
    "Punjabi": ("languages", ()),
    "Tamil": ("languages", ()),
    "Telugu": ("languages", ()),
    "Marathi": ("languages", ()),
    "Gujarati": ("languages", ()),
    "Malayalam": ("languages", ()),
    "Kannada": ("languages", ()),
    "Sinhala": ("languages", ()),
    "Nepali": ("languages", ()),
    "Thai": ("languages", ()),
    "Vietnamese": ("languages", ()),
    "Indonesian": ("languages", ("bahasa indonesia",)),
    "Malay": ("languages", ("bahasa melayu",)),
    "Filipino": ("languages", ("tagalog",)),
    "Korean": ("languages", ()),
    "Cantonese": ("languages", ()),
    "Swahili": ("languages", ("kiswahili",)),
    "Amharic": ("languages", ()),
    "Somali": ("languages", ()),
    "Yoruba": ("languages", ()),
    "Hausa": ("languages", ()),
    "Igbo": ("languages", ()),
    "Zulu": ("languages", ()),
    "Afrikaans": ("languages", ()),
    "Georgian": ("languages", ()),
    "Armenian": ("languages", ()),
    "Azerbaijani": ("languages", ("azeri",)),
    "Kazakh": ("languages", ()),
    "Uzbek": ("languages", ()),
    "Mongolian": ("languages", ()),
    "Burmese": ("languages", ("myanmar language",)),
    "Khmer": ("languages", ()),
    "Lao": ("languages", ()),
    "Catalan": ("languages", ("catala",)),
    "Basque": ("languages", ("euskara",)),
    "Galician": ("languages", ("galego",)),
    "Welsh": ("languages", ("cymraeg",)),
    "Irish": ("languages", ("gaeilge",)),
    "Maltese": ("languages", ()),
    "Luxembourgish": ("languages", ()),
    "Faroese": ("languages", ()),
    "Sign Language": ("languages", ("asl", "bsl", "norwegian sign language")),
}

# Noise words stripped before matching so "strong Python skills" hits "Python".
_QUALIFIERS = (
    "advanced", "expert", "expertise in", "expert in", "strong", "proficient in", "proficiency in",
    "proficient", "working knowledge of", "knowledge of", "experience with", "experience in",
    "hands-on", "hands on", "basic", "intermediate", "good", "excellent", "solid", "deep",
    "extensive", "familiar with", "familiarity with", "skilled in", "skilled", "fluent in", "fluent",
)
_TRAILING = ("skills", "skill", "programming", "development", "developer", "language")

_PUNCT_RE = re.compile(r"[‘’“”\"'`]")
_PAREN_RE = re.compile(r"\((?:[^()]{0,60})\)")
_WS_RE = re.compile(r"\s+")


def _build_alias_index() -> Dict[str, Tuple[str, str]]:
    """alias(lowercase) -> (canonical name, category)."""
    index: Dict[str, Tuple[str, str]] = {}
    for canonical, (category, aliases) in CANONICAL_SKILLS.items():
        index[canonical.lower()] = (canonical, category)
        index[_simplify(canonical)] = (canonical, category)
        for alias in aliases:
            index[alias.lower()] = (canonical, category)
            index[_simplify(alias)] = (canonical, category)
    return index


def _simplify(text: str) -> str:
    """Aggressive key for lookup: lowercase alphanumerics only."""
    return re.sub(r"[^a-z0-9+#]", "", text.lower())


ALIAS_INDEX: Dict[str, Tuple[str, str]] = _build_alias_index()
_MATCH_KEYS: List[str] = sorted({k for k in ALIAS_INDEX if len(k) >= 3})

# Categories that name a specific product or technology. A summary claiming one
# of these is making a checkable factual claim, unlike a practice phrase such as
# "data engineering" which is ordinary paraphrase.
_CONCRETE_CATEGORIES = frozenset(
    {"programming_languages", "frameworks", "databases", "cloud", "tools"}
)


def clean_skill_text(raw: str) -> str:
    """Strip qualifiers, parentheticals and trailing filler from a skill string."""
    text = _PUNCT_RE.sub("", raw or "").strip()
    text = _PAREN_RE.sub(" ", text)
    text = _WS_RE.sub(" ", text).strip(" .,;:-·*")

    lowered = text.lower()
    changed = True
    while changed:
        changed = False
        for qualifier in _QUALIFIERS:
            if lowered.startswith(qualifier + " "):
                text = text[len(qualifier) + 1 :].strip()
                lowered = text.lower()
                changed = True
        for suffix in _TRAILING:
            if lowered.endswith(" " + suffix):
                shorter = text[: -(len(suffix) + 1)].strip()
                # "Python development" is Python, but "Business Development" is
                # not "Business" and "Research and Development" not "Research and".
                if _is_known(shorter):
                    text = shorter
                    lowered = text.lower()
                    changed = True
    return text.strip(" .,;:-")


def _is_known(text: str) -> bool:
    return text.lower() in ALIAS_INDEX or _simplify(text) in ALIAS_INDEX


_PARENTHETICAL_RE = re.compile(r"\(([^)]{2,60})\)")

# "&" only with spaces round it, so R&D, P&L and M&A stay whole.
_COMPOUND_SPLIT_RE = re.compile(r"\s*[/,;]\s*|\s+(?:&|and|with)\s+", re.I)


_SKILL_HEADINGS = frozenset({
    "skills", "technical skills", "key skills", "core skills", "core competencies", "competencies",
    "skills & tools", "skills and tools", "technologies", "tech stack", "technical stack", "it skills",
    "skill set", "skillset", "areas of expertise", "tools & technologies", "tools and technologies",
    "kenntnisse", "fachkenntnisse", "it-kenntnisse", "fähigkeiten", "kompetenzen", "conocimientos",
    "habilidades", "competencias", "aptitudes", "competências", "compétences", "compétences techniques",
    "competenze", "vaardigheden",
})
_LIST_SPLIT_RE = re.compile(r"\s*[,;•·|]\s*")
_LABEL_RE = re.compile(r"^\s*([^\W\d_][^:]{0,30}):\s*(.*)$")
# Labels that start another section, ending the skills list.
_OTHER_SECTIONS = re.compile(
    r"certific|zertifik|education|ausbildung|formaci|formação|experience|erfahrung|experiencia|project|"
    r"reference|hobb|interest|award|publication|summary|profile|contact",
    re.I,
)
# A line that is nothing but another section's heading, which ends the skills
# list too. Needed on its own because a heading pulled out of a PDF often has
# neither capitals nor a colon to recognise it by, and the lines that follow it
# are prose: read as a skills list, "Identified, screened, and engaged 50+
# partners" hands over "Identified" and "screened" as skills. The heading has
# to be the whole line, so a skills row like "Project Management" is kept.
_SECTION_LINE_RE = re.compile(
    r"^\s*(?:(?:work|professional|employment|relevant|other|additional)\s+)?"
    r"(?:certific\w*|zertifik\w*|education|qualifications|ausbildung|formation|formaci\w*|"
    r"experience|erfahrung|experiencia|employment|work\s+history|career\s+history|"
    r"internships?|project\w*|reference\w*|hobb\w*|interests?|award\w*|hono\w*|"
    r"publication\w*|summary|profile|objective|languages?|volunteer\w*|activities|"
    r"achievements?|training|courses?|contact|personal\s+details|utdanning|erfaring)"
    r"(?:\s+(?:and|&|og|und)\s+\w+)?\s*:?\s*$",
    re.I,
)


def skills_listed_in_text(text: Optional[str]) -> List[str]:
    """Items of the CV's own skills list: "SKILLS" then "Python, SQL, Jira".

    Used to catch skills a model left out of a list it was plainly given. Items
    of a comma-style list under a skills heading count, including sub-lists
    such as "Databases: PostgreSQL, Oracle"; a one-per-line list contributes
    only recognised skills, so prose never becomes a skill.
    """
    items: List[str] = []
    lines = (text or "").splitlines()
    for index, line in enumerate(lines):
        heading, _, rest = line.partition(":")
        if heading.strip().lower() not in _SKILL_HEADINGS:
            continue
        block = [rest] if rest.strip() else []
        for following in lines[index + 1:index + 13]:
            label = _LABEL_RE.match(following)
            if not following.strip() or (label and _OTHER_SECTIONS.search(label.group(1))):
                break
            if _SECTION_LINE_RE.match(following):
                break  # another section of the CV starts here
            if label:
                block.append(label.group(2))  # "Databases: PostgreSQL, Oracle"
                continue
            if len(following) <= 40 and not _LIST_SPLIT_RE.search(following) and (
                following.isupper() or following.rstrip().endswith(":")
            ):
                break  # the next heading
            block.append(following)
        for row in block:
            parts = [part.strip(" .-*") for part in _LIST_SPLIT_RE.split(row)]
            listed = len(parts) >= 2
            for part in parts:
                if not part or len(part) > 40 or len(part.split()) > 4 or not re.search(r"[^\W\d_]", part):
                    continue
                if listed or normalize_skill(part)[2]:
                    items.append(part)
    return items


# Words that are a skill only in company: "Machine Learning" is one, "Learning"
# is not. Each is dropped only when the profile holds a longer skill containing
# it, which is what makes the rule safe.
_GENERIC_FRAGMENTS = frozenset({
    "db", "data", "learning", "business", "analysis", "analytics", "development",
    "management", "engineering", "science", "sciences", "server", "systems", "system",
    "technology", "technologies", "software", "hardware", "tools", "tooling", "cloud",
    "computing", "design", "modelling", "modeling", "processing", "programming",
    "administration", "operations", "intelligence", "visualisation", "visualization",
    "communication", "research", "planning", "reporting", "support", "services",
    "service", "quality", "control", "security", "networking", "framework", "frameworks",
    "language", "languages", "platform", "platforms", "database", "databases",
})


def is_generic_fragment(name: str, others: List[str]) -> bool:
    """True when ``name`` is a generic word another listed skill already contains.

    Both halves matter: "Learning" is dropped beside "Machine Learning" and
    kept when nothing longer mentions it, and the match is on whole words, so
    "DB" survives "MongoDB" and goes beside "Qdrant DB".
    """
    word = (name or "").strip().lower()
    if not word or word not in _GENERIC_FRAGMENTS:
        return False
    if len(word) <= 3:
        # A generic abbreviation means nothing alone, whether or not something
        # longer mentions it: a CV wrapping its skills line left "Qdrant" on
        # one line and "DB" on the next, and "DB" became a skill of its own.
        return True
    pattern = re.compile(r"(?<!\w)" + re.escape(word) + r"(?!\w)", re.I)
    return any(
        (other or "").strip().lower() != word and pattern.search(other or "")
        for other in others
    )


# Words that rate a skill rather than name one, so "Advanced Excel" is the
# Excel already on the profile and "Exploratory Data Analysis" is not.
_QUALIFIER_WORDS = frozenset({
    "advanced", "basic", "beginner", "intermediate", "expert", "effective",
    "strong", "proficient", "proficiency", "good", "excellent", "solid",
    "working", "hands-on", "deep", "extensive", "professional", "fluent",
    "competent", "skilled", "experienced", "in", "of", "with", "and",
})


def redundant_variant_names(entries: List[Tuple[str, bool]]) -> List[str]:
    """Skills on one profile that another entry already says, more fully.

    Splitting a compound leaves both halves and the whole: "Business Case &
    Financial Modeling" yields "Business Case", which then sits beside the
    "Business Case Modeling" the CV also lists. One of them is noise.

    Which one goes depends on what the canonical table knows. Two recognised
    names are two real skills - "SQL" belongs beside "Microsoft SQL Server" -
    so both stay. Where only one is recognised, that one stays. Where neither
    is, the longer name is the one the CV wrote out, so the shorter goes.

    ``entries`` is ``[(name, recognised), ...]``; the names to drop come back.
    """
    drop: set = set()
    for index, (name, recognised) in enumerate(entries):
        word = (name or "").strip()
        if not word:
            continue
        pattern = re.compile(r"(?<!\w)" + re.escape(word) + r"(?!\w)", re.I)
        for other_index, (other, other_recognised) in enumerate(entries):
            if other_index == index or not other:
                continue
            if len(other) <= len(word) or not pattern.search(other):
                continue
            # `word` is written inside the longer `other`.
            if recognised and other_recognised:
                continue                    # two real skills, one inside the other
            if recognised:
                # Only a rating of the same skill goes. "Exploratory Data
                # Analysis" names a technique of its own and stays beside
                # "Data Analysis"; "Advanced Excel" is just Excel.
                extra = {
                    part.strip(".,").lower()
                    for part in re.split(r"[\s/]+", other)
                    if part.strip(".,")
                } - {
                    part.strip(".,").lower()
                    for part in re.split(r"[\s/]+", word)
                    if part.strip(".,")
                }
                if extra and extra <= _QUALIFIER_WORDS:
                    drop.add(other.strip())
            else:
                drop.add(word)              # a half of a phrase listed in full
    return sorted(drop)


def skills_in_parentheses(raw: str) -> List[str]:
    """Known skills written inside a parenthesis: "CRM (Salesforce)".

    Cleaning a skill drops its parenthetical, which is right for "Excel
    (Advanced)" and wrong for "CRM (Salesforce)" or "Python (Pandas)": the
    candidate named a second tool there and the profile lost it. Only names the
    canonical table recognises are taken, so a qualifier stays dropped.
    """
    found: List[str] = []
    outside = clean_skill_text(raw).lower()
    for inside in _PARENTHETICAL_RE.findall(raw or ""):
        for part in re.split(r"\s*[,/;]\s*|\s+and\s+", inside):
            part = part.strip()
            if not part or len(part.split()) > 3:
                continue
            canonical, _, recognised = normalize_skill(part)
            if recognised and canonical.lower() != outside:
                found.append(canonical)
    return found


# "English - Native", "Norwegian (A2)", "German: fluent": the language, then
# how well it is spoken.
_LANGUAGE_LEVEL_RE = re.compile(r"^\s*([^-:(\u2013\u2014]{2,40}?)\s*(?:[-:\u2013\u2014]|\()\s*(.+?)\)?\s*$")
_LANGUAGE_HEADING_RE = re.compile(
    r"^[\s\-*\u2022]*(?:languages?|language\s+skills|spoken\s+languages?|"
    r"spr[a\u00e5]k|sprachen|langues|idiomas|lingue)\s*:?\s*(.*)$",
    re.I,
)


def split_language_level(raw: str) -> Tuple[str, Optional[str]]:
    """Split "English - Native" into the language and the level.

    Returns the text unchanged when the first half is not a language the table
    knows, so "Microsoft Office (Word/Excel)" and "Excel (Advanced)" are left
    for the ordinary skill path to handle.
    """
    text = (raw or "").strip()
    if not text:
        return text, None
    match = _LANGUAGE_LEVEL_RE.match(text)
    if not match:
        return text, None
    head, level = match.group(1).strip(), match.group(2).strip(" .,;)")
    canonical, category, recognised = normalize_skill(head)
    if not recognised or category != "languages":
        return text, None
    return canonical, (level[:40] or None)


def languages_listed_in_text(text: Optional[str]) -> List[Tuple[str, Optional[str]]]:
    """The languages section of a CV, as (language, level) pairs.

    A model fills its languages bucket inconsistently - three CVs in a corpus
    of fourteen came back with none at all, though each prints a languages
    section - and spoken languages are worth as much to a recruiter screening
    across the Nordics as any tool. Only languages the canonical table knows
    are taken, so a sentence in that section adds nothing.
    """
    found: List[Tuple[str, Optional[str]]] = []
    seen = set()
    lines = (text or "").splitlines()
    for index, line in enumerate(lines):
        heading = _LANGUAGE_HEADING_RE.match(line)
        if not heading:
            continue
        block = [heading.group(1)] if heading.group(1).strip() else []
        for following in lines[index + 1:index + 8]:
            if not following.strip() or _SECTION_LINE_RE.match(following):
                break
            block.append(following)
        for row in block:
            for part in _LIST_SPLIT_RE.split(row):
                part = part.strip(" .-*\u2022")
                if not part or len(part) > 60:
                    continue
                name, level = split_language_level(part)
                canonical, category, recognised = normalize_skill(name)
                if not recognised or category != "languages":
                    continue
                if canonical.lower() in seen:
                    continue
                seen.add(canonical.lower())
                found.append((canonical, level))
    return found


def split_compound_skill(raw: str) -> List[str]:
    """Split "HTML / CSS" or "Python, SQL" into separate skills.

    Stored whole, a compound matched neither "CSS" nor "Python" in a job
    description. Known compounds ("CI/CD", "PL/SQL", "A/B Testing"), phrases in
    which no part is a known skill ("Sales and Marketing", "R&D") and anything
    with a parenthesis stay whole.
    """
    text = (raw or "").strip()
    if not text or "(" in text or normalize_skill(text)[2]:
        return [raw]
    parts = [part.strip(" .") for part in _COMPOUND_SPLIT_RE.split(text) if part.strip(" .")]
    if len(parts) < 2 or any(len(part.split()) > 3 for part in parts):
        return [raw]
    if not any(normalize_skill(part)[2] for part in parts):
        return [raw]
    return parts


# Cue words for a skill the table does not list. Filing everything unknown as
# "technical" was the old behaviour and it read as nonsense on a profile:
# "Cross-cultural communication" and "Tender management" both showed up as
# technical skills. A cue that matches decides the category outright; a cue that
# does not leaves the model's own category in place.
_SOFT_CUES = (
    "communicat", "teamwork", "team player", "collaborat", "interpersonal", "people skills",
    "social skills", "mentor", "coach", "motivat", "attitude", "ethic", "adaptab", "flexib",
    "resilien", "empath", "listening", "creativ", "initiative", "proactiv", "attention to detail",
    "detail-oriented", "detail oriented", "diligen", "punctual", "reliab", "dependab", "patien",
    "curios", "willingness", "enthusias", "passion", "integrity", "honest", "organised",
    "organized", "organisational", "organizational", "time management", "multitask", "multi-task",
    "prioriti", "critical thinking", "problem solving", "problem-solving", "decision making",
    "decision-making", "conflict", "negotiat", "persuas", "influenc", "public speaking",
    "storytell", "cultural awareness", "cross-cultural", "cross cultural", "intercultural",
    "emotional intelligence", "self-motivat", "self motivat", "independen", "autonom",
    "under pressure", "stress", "mindset", "fast learner", "quick learner", "eager to learn",
    "willing to learn", "growth", "work-life", "empowerment", "facilitat", "delegat",
)
_TECH_CUES = (
    "programming", "coding", "scripting", "software", "developer", "algorithm", "database",
    " sql", "sql ", "api", "cloud", "server", "network", "cyber", "encrypt", "devops", "docker",
    "kubernetes", "linux", "unix", "windows server", "automation", "testing", "debug",
    "machine learning", "deep learning", "neural", "data science", "data engineer", "analytics",
    "statistic", "simulation", "cad", "3d", "electric", "mechanic", "electronic", "hardware",
    "firmware", "embedded", "robot", "plc", "hydraulic", "pneumatic", "machining", "welding",
    "calibration", "instrumentation", "gis", "laboratory", "chromatograph", "microscop",
    "sequencing", "assay", "computer", "technical", "engineering", "mathemat", "numerical",
    "optimisation", "optimization", "modelling", "modeling", "web", "frontend", "front-end",
    "backend", "back-end", "etl", "pipeline", "dashboard", "visualis", "visualiz", "query",
    "scraping", "integration", "migration", "architecture", "infrastructure", "virtualis",
    "virtualiz", "operating system", "troubleshoot", "framework", "platform", "library",
    "sdk", "protocol", "stack", "kernel", "driver", "compiler", "runtime",
    " ai ", "artificial intelligence", "tooling", "no-code", "low-code",
)
_DOMAIN_CUES = (
    "management", "managing", "strategy", "strategic", "marketing", "sales", "procurement",
    "purchasing", "supply", "logistics", "inventory", "warehouse", "finance", "financial",
    "account", "audit", "tax", "budget", "forecast", "invoic", "payroll", "compliance",
    "regulat", "legal", "law", "contract", "tender", "bid", "recruit", "onboarding", "training",
    "market", "customer", "client", "retail", "commerce", "banking", "insurance", "healthcare",
    "clinical", "medical", "pharma", "education", "teaching", "tutoring", "construction",
    "energy", "oil", "gas", "renewable", "sustainab", "esg", "quality", "lean", "sigma",
    "process", "operations", "planning", "project", "programme", "product", "business",
    "industry", "stakeholder", "reporting", "administration", "coordination", "export",
    "import", "customs", "shipping", "transport", "tourism", "hospitality", "hotel",
    "restaurant", "agricultur", "fisher", "aquacultur", "mining", "maritime", "aviation",
    "real estate", "property", "facility", "facilities", "human resources", "payment",
    "pricing", "revenue", "profit", "cost", "risk", "governance", "policy", "public sector",
)
# A single word that looks like a product: "PowerApps", "RStudio", "SAP2000", "Rhino3D".
_PRODUCT_SHAPE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9.+#/-]*$")
_INTERNAL_CAPITAL_RE = re.compile(r"[a-z][A-Z]")


def classify_unknown_skill(text: str) -> Tuple[str, bool]:
    """Category for a skill the canonical table does not hold.

    Returns ``(category, definite)``. ``definite`` is True when a cue word
    decided it, which is strong enough to override the category a small model
    guessed; otherwise the shape of the string was all there was to go on.
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return "technical", False

    words = cleaned.split()
    # A named piece of software the table does not list: "Rhino3D", "SAP2000".
    # Checked before the cue words, which are unreliable inside a product name.
    if len(words) == 1 and _PRODUCT_SHAPE_RE.match(cleaned) and (
        _INTERNAL_CAPITAL_RE.search(cleaned)
        or any(ch.isdigit() for ch in cleaned)
        or "." in cleaned
    ):
        return "tools", False

    lowered = f" {cleaned.lower()} "
    for cue in _SOFT_CUES:
        if cue in lowered:
            return "soft_skills", True

    def first_cue(cues: Tuple[str, ...]) -> Optional[int]:
        found = [lowered.find(cue) for cue in cues if cue in lowered]
        return min(found) if found else None

    # "Supply chain optimisation" is supply-chain knowledge; "data analytics" is
    # technical. Whichever subject comes first in the phrase decides.
    technical_at, domain_at = first_cue(_TECH_CUES), first_cue(_DOMAIN_CUES)
    if technical_at is not None and domain_at is not None:
        return ("technical", True) if technical_at < domain_at else ("domain", True)
    if technical_at is not None:
        return "technical", True
    if domain_at is not None:
        return "domain", True

    if len(words) >= 2:
        # A phrase with no technical cue reads as business knowledge.
        return "domain", False
    return "technical", False


# Endings that mark a word taken from the middle of a sentence: "screened",
# "actionable", "independently". "-ing" is deliberately absent, because
# Marketing, Planning, Engineering and Reporting are skills people are hired
# for, and the test below also insists on lower case, because a skills list
# keeps its capitals - "Adaptable", "Creative", "Assembly" and "Supply" are
# real skills of exactly this shape and are left alone.
_PROSE_ENDINGS = ("ed", "ly", "able", "ible", "ive")


def looks_like_prose(text: str) -> bool:
    """True for a lower-case single word that reads as prose, not a skill.

    Only ever asked about a skill the canonical table does not hold, so a real
    skill written like this - "pandas", "numpy" - is handled by listing it
    there. Phrases are left alone: "Data-driven decision making" is a skill,
    "driven" on its own is not.
    """
    cleaned = (text or "").strip()
    if not cleaned or not cleaned.isalpha() or not cleaned.islower():
        return False
    return len(cleaned) > 4 and cleaned.endswith(_PROSE_ENDINGS)


@lru_cache(maxsize=8192)
def normalize_skill(raw: str, fuzzy_threshold: int = 92) -> Tuple[str, str, bool]:
    """Return ``(canonical_name, category, was_recognised)``.

    Unrecognised skills keep their cleaned original text and are categorised
    from their wording, so an unlisted soft skill is not filed as technical.
    """
    cleaned = clean_skill_text(raw)
    if not cleaned:
        return "", "technical", False

    for key in (cleaned.lower(), _simplify(cleaned)):
        hit = ALIAS_INDEX.get(key)
        if hit:
            return hit[0], hit[1], True

    simplified = _simplify(cleaned)
    if len(simplified) >= 4:
        match = process.extractOne(
            simplified, _MATCH_KEYS, scorer=fuzz.ratio, score_cutoff=fuzzy_threshold
        )
        if match:
            canonical, category = ALIAS_INDEX[match[0]]
            return canonical, category, True

    # Preserve the recruiter-visible casing of an unknown skill.
    return cleaned[:120], classify_unknown_skill(cleaned)[0], False


def normalize_skill_with_category(raw: str, declared_category: Optional[str]) -> Tuple[str, str, bool]:
    """Normalise a skill and settle its category.

    The canonical table is authoritative: a small model that files "AWS" under
    ``technical`` gets corrected to ``cloud``. For a skill the table does not
    hold, a cue word in the skill's own wording beats the model's guess -
    "Cross-cultural communication" is a soft skill wherever the model put it -
    and the model's category is kept only when the wording gives no cue.
    """
    canonical, category, recognised = normalize_skill(raw)
    if not canonical:
        return "", declared_category or "technical", False
    if recognised:
        return canonical, category, True

    inferred, definite = classify_unknown_skill(canonical)
    # "technical" is the catch-all a small model reaches for, so it counts as no
    # opinion at all; any other category means it saw something in the CV.
    if definite or not declared_category or declared_category == "technical":
        return canonical, inferred, False
    return canonical, declared_category, False


def _boundary_pattern(term: str) -> re.Pattern[str]:
    """Word-boundary regex for a skill name.

    Custom boundaries rather than ``\\b`` because skill names legitimately end in
    non-word characters: "C++", "C#", ".NET", "Node.js".
    """
    escaped = re.escape(term)
    return re.compile(rf"(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])", re.I)


@lru_cache(maxsize=4096)
def _surface_forms(canonical: str) -> Tuple[str, ...]:
    """Every spelling that would count as evidence for a canonical skill."""
    entry = CANONICAL_SKILLS.get(canonical)
    forms = {canonical}
    if entry:
        forms.update(entry[1])
    # "Node.js" is often written "nodejs"; "scikit-learn" as "scikit learn".
    for form in list(forms):
        forms.add(form.replace(".", ""))
        forms.add(form.replace("-", " "))
        forms.add(form.replace(" ", ""))
    return tuple(f for f in forms if len(f) >= 1)


def skill_appears_in_text(canonical: str, raw: str, text: str) -> bool:
    """True when a skill is actually written somewhere in the CV.

    Guards against a small model inventing skills: an unverifiable skill would
    otherwise inflate the skills component of the ATS score.
    """
    if not text:
        # With no source text to check against, do not accuse the model.
        return True

    haystack = " ".join(text.split())
    candidates = {raw.strip(), canonical, *_surface_forms(canonical)}
    for term in candidates:
        term = term.strip()
        if not term:
            continue
        if _boundary_pattern(term).search(haystack):
            return True
    return False


# Product names that are ordinary words too. Each is still picked up from the
# CV's own skills list and from what the model returns; only the sweep through
# the document body skips them, where "Spring 2024", "express my interest" in a
# cover letter and a Python lambda would otherwise each become a skill.
_AMBIGUOUS_IN_PROSE = frozenset(
    {"express", "spring", "spark", "swift", "lambda", "shell", "rust", "flask"}
)

# Links and addresses, removed before the sweep: a skill named only inside a web
# address was never claimed. "github.com/someone" in a contact line would
# otherwise put Git on nearly every developer's profile, and a portfolio domain
# would hand over whatever it happens to spell. A "javascript:" URI is here for
# a sharper reason: a CV carrying "<iframe src=javascript:alert(1)>" would
# otherwise have planted JavaScript on the profile, and skills carry the largest
# weight in the ATS score.
#
# The schemes are listed rather than matched as "word then colon", which would
# swallow a CV's own "Databases:PostgreSQL" heading, and the top-level domains
# are listed rather than matched as "dot something", so that Node.js,
# Express.js and .NET - skill names with a dot in them - survive.
_URLISH_RE = re.compile(
    r"(?:https?|javascript|vbscript|data|file|mailto|tel):(?://)?\S+"
    r"|www\.\S+"
    r"|[^\s@]+@[^\s@]+\.[A-Za-z]{2,}"
    r"|\b(?:[A-Za-z0-9-]+\.)+(?:com|org|net|io|dev|ai|co|me|app|edu|gov|info|xyz|"
    r"in|uk|no|se|dk|fi|de|fr|nl|eu)\b(?:/\S*)?",
    re.I,
)


def concrete_skills_in_text(text: Optional[str]) -> List[Tuple[str, str]]:
    """Products and technologies named anywhere in the CV, as ``(name, category)``.

    The skills list is not the only place a CV names a tool. "Developed backend
    services using FastAPI, PostgreSQL and Docker" names three, and a model
    asked for a skills list returns the ones written in prose only sometimes:
    the same CV read in October and in November gave Docker both times, because
    it is in the skills list too, and FastAPI and PostgreSQL only in October. A
    recruiter filtering on FastAPI should find that candidate either way.

    Only concrete categories are swept. A named product is either written on the
    CV or it is not, whereas a practice phrase such as "data management" turns up
    in prose as ordinary paraphrase and would become a skill nobody claimed.
    Names under three characters are skipped, because "R", "C" and "Go" sit
    inside ordinary words too readily to be worth the noise, and so are the
    spellings that are ordinary words in their own right. Markup and web
    addresses come out first, so neither a profile link nor a tag a CV carries
    as literal text is read as a skill.
    """
    if not text:
        return []

    haystack = " ".join(_URLISH_RE.sub(" ", strip_html(text)).split())
    found: List[Tuple[str, str]] = []
    for canonical, (category, _) in CANONICAL_SKILLS.items():
        if category not in _CONCRETE_CATEGORIES or len(canonical) < 3:
            continue
        for form in _surface_forms(canonical):
            if len(form) < 3 or form.lower() in _AMBIGUOUS_IN_PROSE:
                continue
            if _boundary_pattern(form).search(haystack):
                found.append((canonical, category))
                break
    return found


def unsupported_skills_in_text(claim: str, source_text: str) -> List[str]:
    """Canonical skills named in ``claim`` that the CV never mentions.

    Used to check a model-written summary against the source document. A small
    model will occasionally add plausible-sounding tools to a summary even when
    they were not in the facts it was given, and a recruiter reading that would
    be misled.
    """
    if not claim or not source_text:
        return []

    haystack = " ".join(source_text.split())
    needle = " ".join(claim.split())
    unsupported: List[str] = []

    for canonical, (category, _) in CANONICAL_SKILLS.items():
        # Only named products and technologies are checked. Generic practice
        # phrases such as "data engineering" or "problem solving" appear
        # naturally in prose as paraphrase, and flagging those would reject
        # perfectly good summaries.
        if category not in _CONCRETE_CATEGORIES:
            continue
        # Skip one- and two-character names, whose letters appear everywhere.
        if len(canonical) < 3:
            continue
        if not _boundary_pattern(canonical).search(needle):
            continue
        if not skill_appears_in_text(canonical, canonical, haystack):
            unsupported.append(canonical)

    return unsupported


def skills_match(a: str, b: str, threshold: int = 88) -> bool:
    """True when two skill strings denote the same skill."""
    canonical_a, _, _ = normalize_skill(a)
    canonical_b, _, _ = normalize_skill(b)
    if not canonical_a or not canonical_b:
        return False
    if canonical_a.lower() == canonical_b.lower():
        return True
    simple_a, simple_b = _simplify(canonical_a), _simplify(canonical_b)
    if simple_a == simple_b:
        return True
    # Short names such as "R", "C" and "Go" produce false positives under
    # fuzzy comparison, so they must match exactly.
    if min(len(simple_a), len(simple_b)) <= 3:
        return False
    return fuzz.ratio(simple_a, simple_b) >= threshold
