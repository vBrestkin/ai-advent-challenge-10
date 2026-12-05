Feature: RAG experiment with comparable question pairs
  Scenario: The prompt differs only by the retrieved context
    Given an archive index and a recording answer model
    When the same question is answered with and without RAG
    Then the same system instructions are used and only RAG sees the answer chunk

  Scenario: Retrieval and generation errors are distinguishable
    Given control questions with a source and an evidence anchor
    When several responses and contexts are evaluated
    Then an unsupported correct answer and each failure have separate labels

  Scenario: Invalid embeddings stop search before generation
    Given a question and a stored vector of the wrong dimension
    When the retrieval is requested
    Then a vector dimension error is returned

  Scenario: A failed RAG answer resumes without paying for the completed baseline again
    Given control questions with a source and an evidence anchor
    And one valid control question and an interrupted paid run
    When the benchmark resumes
    Then it performs only the missing RAG request
