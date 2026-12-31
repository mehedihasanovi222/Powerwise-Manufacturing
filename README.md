# Task: Complete Repository Audit and Professional README.md for PowerWise

Act as a senior software architect, full-stack engineer, ML engineer, technical documentation specialist, and hackathon submission reviewer.

Your task is to thoroughly inspect the existing PowerWise project repository and prepare a complete, professional, technically accurate `README.md` suitable for the SEU CS Spark 2026 Hackathon preliminary submission.

This is a documentation and repository-audit task. Do not rebuild the application.

## 1. Project Identity

Use the following project identity:

**Project Name:** PowerWise

**Full Project Title:** AI-Powered Energy Intelligence & Production Optimization Platform for Manufacturing SMEs

**Project Category:** AI-Powered Energy Management, Energy Forecasting, Anomaly Detection, and Production Optimization.

**Selected Challenge Domain:** Domain A — SDG 8: Decent Work and Economic Growth.

**Selected UN Target:** SDG Target 8.2 — Achieve higher levels of economic productivity through diversification, technological upgrading, and innovation.

**Live Application:** https://powerwise-manufacturings.vercel.app

**Backend API:** https://powerwise-api-orab.onrender.com

**API Documentation:** https://powerwise-api-orab.onrender.com/api/v1/docs

**GitHub Repository:** https://github.com/mehedihasanovi222/Powerwise-Manufacturing

Use PowerWise as the official project name. Do not introduce alternative project names such as "Power Hour Magnification" unless that exact name is verified in the actual project files.

## 2. Explain the Real-World Problem

Clearly explain the actual problem PowerWise addresses.

Manufacturing SMEs face operational difficulties caused by:

- Unstable electricity supply and grid disruptions.
- Unexpected power interruptions and load shedding.
- Variable electricity costs and energy tariffs.
- High backup energy expenses.
- Machine downtime and interrupted production.
- Production delays and difficulty meeting order deadlines.
- Limited visibility into energy consumption patterns.
- Difficulty coordinating energy availability with production schedules.
- Lack of accessible data-driven decision support.

Explain how these problems can increase operating costs, reduce productivity, interrupt production, and affect the ability of manufacturing SMEs to meet delivery deadlines.

Then explain how PowerWise addresses these challenges through energy data analysis, forecasting, anomaly detection, disruption awareness, production planning, and decision support.

Do not exaggerate the platform's actual impact. Do not claim that it has eliminated load shedding, guaranteed uninterrupted production, or generated measured financial savings.

## 3. Explain the Proposed Solution

Describe the platform's central workflow:

Energy Data → Energy Analytics → Forecasting → Anomaly Detection → Production Impact Assessment → Production Optimization → Business Decision Support.

Explain how the connected modules help an Operations Manager understand energy conditions and make better operational decisions.

Describe the target users, especially Operations Managers and decision-makers at manufacturing SMEs.

## 4. Thoroughly Audit the Actual Repository

Before writing the README, inspect the existing source code and project structure.

Inspect relevant files, including:

- Frontend source files.
- Backend source files.
- React components and application pages.
- Frontend service and API integration files.
- Backend API routers and endpoints.
- Database models and schemas.
- Authentication and authorization implementation.
- Database migrations.
- Machine learning scripts and model artifacts.
- Model metadata and feature engineering files.
- Configuration files.
- Environment example files.
- Dependency and lock files.
- Test files.
- Deployment configuration.
- Existing documentation.

Inspect `package.json`, package lock files, Python requirements, and all relevant configuration files to determine the actual dependency versions.

Do not invent libraries, APIs, endpoints, models, features, database tables, or technologies.

If a claimed feature cannot be verified from the repository, identify it as unverified rather than presenting it as fully implemented.

## 5. Document All Actual Application Features

Inspect each application page and its implementation.

Document the actual functionality of:

1. Overview Dashboard
2. Energy Analytics and Monitoring
3. Demand Forecasting
4. Anomaly Detection
5. Production Planner
6. Data Management
7. Reports
8. Settings
9. Login and Authentication
10. AI Advisor

For every feature, explain:

- What problem it addresses.
- What input it receives.
- How it processes the information.
- What results it presents.
- How it connects to the backend, database, or ML services.
- Whether it is fully implemented, partially implemented, or currently unverified.

Do not describe a frontend placeholder as a functioning backend feature.

Clearly distinguish historical analytics, statistical forecasts, trained ML predictions, rule-based detection, and AI-generated explanations.

## 6. Explain the Machine Learning Implementation

Inspect the actual ML training code, model artifacts, metadata, feature engineering, prediction service, and backend integration.

The known model information is:

**Dataset:** UCI Steel Industry Energy Consumption (UCI Dataset ID: 851)

**Dataset Period:** 2018 historical energy consumption data.

**Model:** HistGradientBoostingRegressor.

**Model Name:** PowerWise Energy Forecast Model v1.

**Prediction Task:** Next-hour energy consumption forecasting.

**Feature Engineering:** Lag features, shifted rolling statistics, cyclical time features, and weekend indicators.

**Known Feature Count:** 25.

**Known Evaluation Results:**
- Test MAE: approximately 21.750819 kWh.
- Test RMSE: approximately 41.455292 kWh.
- Test WAPE: approximately 22.147%.
- Previous-hour baseline MAE: approximately 39.807091 kWh.

**Known Data Split:**
- Training: 6,014 observations.
- Validation: 1,289 observations.
- Testing: 1,289 observations.

Verify these values against the actual model metadata and evaluation files before including them.

Explain the prediction workflow, feature preparation, trained model loading, inference, and API integration.

Document the actual prediction endpoint if it exists:

`POST /api/v1/organizations/{organization_id}/forecasts/predict-next-hour`

Important:

- This trained ML model is a next-hour prediction model.
- Do not claim that it directly predicts 24 hours, 72 hours, 7 days, or 30 days.
- Do not claim that recursive multi-horizon forecasting performs reliably if the evaluation does not support that.
- The Demand Forecasting frontend may use Holt's Exponential Smoothing or another statistical method. Inspect the implementation and clearly distinguish it from the trained HistGradientBoostingRegressor model.
- Never represent statistical forecasting as the trained ML model.
- Explain model limitations, dataset limitations, and evaluation limitations honestly.

## 7. Explain the Technical Architecture

Document the actual architecture based on the repository.

The known architecture includes:

**Frontend**
- React
- Vite
- JavaScript/JSX
- Actual UI and visualization libraries found in the dependency files.

**Backend**
- Python
- FastAPI
- SQLAlchemy
- PostgreSQL
- Alembic
- JWT-based authentication

**Machine Learning**
- Python
- Scikit-learn
- HistGradientBoostingRegressor
- Actual feature engineering and model-loading implementation.

**AI Integration**
- Google Gemini API integration.
- Server-side API configuration.
- Actual Advisor service implementation.

**Deployment**
- GitHub
- Vercel
- Render
- Render PostgreSQL

Only include technologies confirmed by the repository.

Explain the relationship between frontend, backend, database, ML model, and external AI service.

Include a clear Mermaid architecture diagram if the README renderer supports Mermaid.

## 8. Explain Backend, Database, and Security

Inspect and describe:

- API structure and versioning.
- Authentication and JWT handling.
- Organization and facility isolation.
- User roles and access control.
- Database architecture.
- ORM models.
- Database migration strategy.
- Audit logging.
- Input validation.
- Environment-variable configuration.
- CORS configuration.
- API error handling.

Do not expose real passwords, tokens, private keys, database URLs, or other secrets.

Explain that sensitive API keys are configured on the backend through environment variables.

Never copy secret values from local files into the README.

## 9. Explain AI Tools and Third-Party Contributions

This section is mandatory and must be transparent.

The project used the following AI tools during development:

### ChatGPT — OpenAI
Document its actual use in areas such as:
- Technical planning and problem analysis.
- Architecture discussions.
- Code assistance and debugging.
- Implementation guidance.
- Documentation preparation.

### Claude — Anthropic
Document its actual contribution based on the available project-development information. Do not invent specific contributions that cannot be verified.

### Google AI Studio
Document its use for:
- AI-assisted project development.
- Code generation and refinement.
- Code review and debugging.
- Backend and frontend implementation assistance.
- AI Advisor integration work.

### Google Gemini API
Inspect the backend integration and explain its intended runtime role in the AI Advisor, including the actual model configuration and API flow.

Clearly distinguish:
- AI tools used during software development.
- AI models integrated into the running application.
- The ML model trained for energy forecasting.

Do not suggest that ChatGPT, Claude, or Google AI Studio trained the energy forecasting model unless the repository proves that claim.

Explain what was AI-assisted and what the project team implemented, configured, integrated, reviewed, and tested.

Also inspect and disclose other third-party dependencies, datasets, APIs, hosting providers, libraries, and external services actually used.

Include licensing and attribution information where verified.

## 10. Explain the Dataset

Document the actual dataset used for model training and any other data sources verified in the repository.

For the known UCI Steel Industry Energy Consumption dataset, inspect and verify:

- Dataset source and official URL.
- Dataset identifier.
- Time period.
- Features and target.
- Data preprocessing.
- Missing-value handling, if implemented.
- Feature engineering.
- Train/validation/test methodology.
- Dataset license and attribution requirements.

Explain that historical training data is not the same as live industrial sensor data.

Clearly distinguish the training dataset from CSV files uploaded by application users.

Do not claim that the platform is connected to a live electricity provider, national grid API, or factory sensor network unless implemented and verified.

## 11. CSV Upload and Data Processing

Inspect the actual Data Management implementation.

Document:

- Supported upload format.
- Actual CSV validation rules.
- Column mapping.
- Data preview.
- Data ingestion and persistence.
- Analysis workflow.
- Error handling.
- File size restrictions.
- Supported data fields, based on the actual code.

The known application supports CSV uploads, with a maximum size of 25 MB. Verify this against the implementation.

Do not claim PDF upload support.

Explain how uploaded data is used by the relevant analytics and forecasting modules.

## 12. AI Advisor: Honest Implementation Status

Inspect the current AI Advisor source code and API endpoints.

Document the intended functionality:

- Grounded explanations based on actual persisted analysis results.
- Proactive analytical insights.
- Follow-up chat.
- Organization-scoped context.
- Server-side Gemini integration.
- Controlled conversation history.

The known implementation uses the Gemini Interactions API, with server-side configuration and `store=False`. Verify this in the source code.

Important live-status disclosure:

The latest live deployment has shown an issue where AI Advisor chat does not reliably return an answer. Do not claim that the AI Advisor is fully functional in production unless a successful live test proves it.

Distinguish source-code integration from verified production functionality.

Mention the issue honestly under Known Limitations or Current Verification Status.

## 13. Production Planning and Business Impact

Inspect the actual Production Planner implementation.

Explain how the platform handles relevant information such as:

- Production orders.
- Production deadlines.
- Machine capacity and availability.
- Shift scheduling.
- Energy constraints.
- Disruptions.
- Scheduling alternatives.
- Production impact.
- Cost and deadline considerations.

Document only the calculations, decision logic, and recommendations actually implemented.

Clearly distinguish estimated business impact from measured real-world savings.

Do not invent financial benefits, percentages, productivity gains, or successful factory deployments.

## 14. Deployment and Live Links

Include a clear section with the deployed links:

**Live Application:**  
https://powerwise-manufacturings.vercel.app

**Backend API:**  
https://powerwise-api-orab.onrender.com

**Backend API Documentation:**  
https://powerwise-api-orab.onrender.com/api/v1/docs

Explain the deployment architecture:

- Frontend deployed on Vercel.
- Backend deployed on Render.
- PostgreSQL hosted on Render.

Explain the actual frontend-to-backend configuration using `VITE_API_BASE_URL`.

Explain relevant backend environment variables, including:

- `DATABASE_URL`
- `JWT_SECRET_KEY`
- `CORS_ORIGINS`
- `GEMINI_API_KEY`
- `GEMINI_MODEL`
- `ADVISOR_TIMEOUT_SECONDS`
- `ADVISOR_MAX_OUTPUT_TOKENS`

Use placeholder values only. Never include real credentials or secrets.

## 15. Demo Access — Leave Credentials Blank

Create a clearly visible section near the top of README.md titled:

`## Demo Access`

Include these fields exactly as placeholders:

**Live Application:** https://powerwise-manufacturings.vercel.app

**Demo Login Email:** [ADD DEMO EMAIL HERE]

**Demo Login Password:** [ADD DEMO PASSWORD HERE]

**User Role:** [ADD VERIFIED DEMO ROLE HERE]

Do not generate a fake email or password.

Do not include the developer's personal credentials.

The placeholders must remain easy for the team to replace manually.

Explain that judges should be able to access the provided pre-created demo account without registration or manual approval, as required by the hackathon booklet.

Do not claim a working demo account exists unless it has actually been created and tested.

## 16. Local Installation and Setup Instructions

Write accurate, step-by-step installation instructions based on the actual repository.

Include:

- Prerequisites.
- Supported Python version.
- Supported Node.js version.
- Repository cloning.
- Frontend dependency installation.
- Backend virtual environment creation.
- Backend dependency installation.
- Environment variable setup.
- PostgreSQL configuration.
- Alembic migration commands.
- Backend startup command.
- Frontend startup command.
- Local API documentation address.
- Common troubleshooting information.

Inspect the actual files before writing commands.

Do not invent script names, package commands, environment variables, or configuration filenames.

Provide Windows PowerShell commands where appropriate, since the development environment is Windows.

## 17. Testing and Verification

Inspect all available tests and test-related scripts.

Explain:

- What automated tests exist.
- How to execute them.
- What each test area covers.
- Which checks were actually executed.
- Which tests remain unverified.

Do not claim that `pytest`, integration tests, security tests, database tests, or live Gemini API tests passed unless actual execution evidence exists.

Distinguish:
- Static code checks.
- Frontend build and lint checks.
- Unit tests.
- Integration tests.
- Live deployment tests.
- Manual browser verification.

Do not invent test results.

## 18. Sample Data and Reproducibility

Inspect whether the repository contains safe synthetic/sample CSV files.

If samples exist, document their paths and how to use them.

If no sample file exists, state that clearly.

Do not add personal data or confidential factory data.

Explain how evaluators can reproduce the main workflows using safe synthetic data.

Only document test inputs that actually match the application's supported schema.

## 19. Known Limitations and Unsolved Problems

Create an honest, specific limitations section.

Inspect the code and include relevant limitations such as:

- Historical dataset coverage and representativeness.
- Limited generalization from a single factory dataset.
- Next-hour ML prediction scope.
- Lack of verified multi-horizon ML forecasting.
- Need for more real-world factory data.
- Need for validation across multiple manufacturing facilities.
- Dependence on correctly formatted CSV data.
- Limited history affecting forecast confidence estimation.
- Lack of verified direct integration with live grid and utility systems.
- AI Advisor production chat issue, if it remains unresolved.
- Lack of independently measured real-world cost savings or productivity improvements.

Only include limitations applicable to the actual project.

Explain what could not be fully addressed within the 24-hour hackathon timeframe and what future development would be needed.

Do not hide incomplete features.

Do not turn a planned feature into an implemented feature.

## 20. Future Development

Explain realistic next steps, such as:

- Training and validating models with data from multiple factories.
- Improved longer-horizon energy forecasting.
- More reliable uncertainty estimation.
- Real-time sensor and utility-data integration.
- Improved disruption and tariff intelligence.
- More robust production scheduling.
- Further AI Advisor reliability and validation.
- Better operational reporting and monitoring.

Clearly label these as future work, not current capabilities.

## 21. Hackathon Compliance and Repository History

The booklet requires an original repository created after the problem booklet was published on 30 December 2026 at 6:00 PM Bangladesh time.

It also requires:

- Public GitHub repository.
- Complete round commit history.
- Exact submission commit reference.
- Dependency versions.
- Build and run instructions.
- Third-party and AI disclosures.
- Safe test materials.

Inspect the available Git history if `.git` is present.

Do not rewrite history, modify commit timestamps, squash commits, force-push, or conceal previous development history.

Do not claim that the repository was created during the competition unless the repository creation date can be verified.

If the repository's creation date or originality compliance cannot be verified, clearly flag this for manual verification instead of claiming compliance.

For the frozen submission, use the actual verified commit information available in the repository. If unavailable, leave an explicit placeholder:

`[VERIFY AND INSERT FROZEN SUBMISSION COMMIT SHA]`

Do not invent a commit hash.

## 22. README Structure and Writing Style

Create a polished README using standard professional Markdown.

Use an appropriate section hierarchy. A suggested structure:

1. Project Title
2. Short Project Description
3. Demo Access
4. Live Application and Important Links
5. Problem Statement
6. Target Users
7. SDG Alignment
8. Proposed Solution
9. Core Features
10. System Architecture
11. Technology Stack
12. Machine Learning Implementation
13. Dataset and Preprocessing
14. Backend and API
15. Database and Security
16. AI Tools and Third-Party Disclosures
17. CSV Data Processing
18. Production Planning
19. Deployment Architecture
20. Installation and Setup
21. Environment Configuration
22. API Documentation
23. Testing and Verification
24. Sample Data
25. Known Limitations
26. Future Development
27. Hackathon Submission Information
28. License and Acknowledgments

You may adjust the order to improve readability.

Writing rules:

- No emojis.
- No decorative symbols.
- No unnecessary marketing language.
- No exaggerated claims.
- No fake statistics.
- No fabricated features.
- No unsupported performance statements.
- Use clear, professional technical English.
- Make explanations detailed enough for judges, developers, and technical reviewers.
- Use tables only where they improve readability.
- Use code blocks for commands and configuration examples.
- Add links to real project resources.
- Use a Mermaid diagram only when technically accurate.
- Keep the document consistent and easy to navigate.

## 23. Important Safety and Scope Rules

This is a README audit and documentation task.

Do not:
- Rewrite application business logic.
- Change ML training code.
- Change model artifacts.
- Modify database schemas or migrations.
- Modify API behavior.
- Change authentication.
- Change frontend components.
- Add mock functionality.
- Add fabricated test results.
- Add fake demo credentials.
- expose API keys, passwords, tokens, database URLs, or private information.
- Delete files.
- Change Git history.
- Commit or push changes.

Only create or update `README.md`.

If the actual repository contradicts the supplied project information, trust the verified source code and report the discrepancy.

If a feature's live operation cannot be verified, explicitly label it as implemented but not live-verified, partially implemented, or currently unavailable.

## 24. Final Output Required

After completing the repository audit:

1. Produce the complete final `README.md`.
2. Ensure it accurately represents the real PowerWise implementation.
3. List any important facts that could not be verified.
4. List any remaining placeholders that require manual completion.
5. Identify any potential hackathon-rule compliance concerns.
6. Confirm that no source code, model artifact, database migration, deployment configuration, or Git history was changed.

Do not commit or push anything.

The README must be comprehensive, honest, professional, and suitable for technical inspection by the SEU CS Spark 2026 judging panel.
