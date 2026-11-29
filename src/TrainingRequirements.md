

Documentation agent
- from code base generate document

--- Review from class - 29 Nov


Coding is lot of coverage
- No interfaces
- Ways to implement
- Surrounding tools to use
- Integration

- Code demonstrates
- Architecture view is good

- How is it implemented in PROD
- References from PROD

- Demo of a system in PROD
    - Evals, Prompts from PROD

- Alternative ways to implement


- Speckit
    - Map the code 
    - database structure 

    - create new code

    - Jira one liner (human)
    - Jira details are created by agent
    - agent codes
    - unit test cases (agent)
    - code review (human)
    - Jira has the list of unit tests to be performed

    - Instructions
        - Do not deviate from ... 
        - Naming standards
            - .Net classes
            - Schema naming conventions
        - By default, it follows the convention from the code
        - Human review - if spotted, instruct the agent to follow standards


Product deployment to client
- ML Product
- Predict compliance and AML cases
- customer score, reduce false positives

- Source data
- Train the models

- xgboost, ...
- code quality checks
- model governance

- PrePROD
    - features
    - model iteration
    - model validation
    - 5+ variations are built
    - Client reviews the model

    - Built on mock data with product company's data

    - Models moved to client site and retrained
    - 

- MLOps product
    - v1 model (champion)
    - challenger
        - vs. champion
    - promote challenger to champion if it performs better
        - data science team produces metrics
    
    - challenger built every 3 months


- Prompt as code
    - prompt is versioned - can be reviewed / audited later

    - Gates 
        - On checkin - run the unit tests <- 
        - on pull request - run unit tests

        - Code vs. Judge
        - Code is the gate to start with
        - Judge - Opus is good - 40x expensive than Haiku 

- Service Desk
- Claims system
    - get the status of my claims
    - submit a claim
    - 

- Exposing chat agent to banking customers
    - Show me my balance
    - KYC update
        - phone number update
    - Show me last transaction from my account / cc ... 
    - investment performance and details
    - 
- MCPs
    - GIT 
    - M365 
    - Google mail, cloud
    - Azure

- React with vscode 


- Jeffries
    - GitHub Copilot for test cases
    - VS Code 



