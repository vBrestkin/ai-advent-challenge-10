Feature: Reliable responses within a local context budget

  Scenario: Invalid citation metadata triggers a bounded correction
    Given a backend that emits one wrong citation and then repairs it
    When the strict local pipeline answers the archive question
    Then one retry repairs the published citation

  Scenario: A valid refusal never triggers a retry
    Given a backend that reports no direct evidence
    When the strict local pipeline answers the archive question
    Then the assistant abstains after one call

  Scenario: Budget violation cannot publish an answer
    Given a backend that fills the local window
    When the strict local pipeline answers the archive question
    Then the resulting answer is withheld

  Scenario: Context compaction preserves literal evidence and source identity
    Given a long retrieved fragment about the archive
    When the text is compressed around the query terms
    Then the compressed text is verbatim and keeps the original chunk ID

  Scenario: Local Ollama is sent an actual schema
    Given a loopback Ollama client and a captured request
    When it generates a structured answer
    Then the HTTP request carries the JSON schema and local window limits

  Scenario: Cloud comparison selects a route without changing the Week 5 defaults
    Given the Week 5 cloud factory is observed without a network request
    When the live Mistral comparison route is selected
    Then the cloud factory observes that route and the original defaults are restored

  Scenario: An offline result can be read in the terminal and in a timestamped log
    Given a saved answer with an exact citation and a fresh work directory
    When the saved answer is displayed
    Then its source is readable in both the terminal and the timestamped log

  Scenario: A new user question is answered using the local index and Ollama
    Given the local search and generation adapters record a new question
    When the user asks about the archive
    Then the question reaches local search and the displayed answer cites its result
