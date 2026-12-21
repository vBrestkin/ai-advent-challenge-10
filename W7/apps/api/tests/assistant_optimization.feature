Feature: Reduce inference for independent workshop questions
  Scenario: Exact public questions share a canonical prompt
    Given a catalog question with different case and terminal punctuation
    When it is matched to the public FAQ
    Then only the canonical public question enters its prompt

  Scenario: Qualifiers and follow-up requests need the full agent
    Given questions that add a qualifier or request an action
    When they are matched to the public FAQ
    Then none use the FAQ route

  Scenario: Compact context preserves the information needed by the agent
    Given a user question with remembered professions and a card excerpt
    When the compact prompt is built
    Then it preserves the question, source text, remembered roles and tool safeguards
    And the card title and metadata are omitted

  Scenario: Cache can only retain a validated answer for one model
    Given a cache and a public catalog question
    When complete and incomplete answers are offered to the cache
    Then only the complete answer can be looked up for its model

  Scenario: Expired and excess answers leave the cache
    Given a cache with one entry and a controllable clock
    When a newer answer is saved and its lifetime passes
    Then both answers have been removed

  Scenario: Concurrent repeats can share one successful generation
    Given a cache and a public catalog question
    When concurrent callers resolve the same question under its cache lock
    Then all callers share one generation

  Scenario: Cancelling a wait does not strand the FAQ lock
    Given a cache and a public catalog question
    When one queued caller is cancelled under its cache lock
    Then a later caller can still acquire that lock

  Scenario: Repeated cold FAQ is refused when its coalescing queue is full
    Given a cache with room for one follower
    When a leader and a follower are already resolving the same cold question
    Then the next follower receives a busy response

  Scenario: The public prompts address the omissions found in the live Mistral replay
    Given incomplete short answers returned by Mistral on the working service
    When the FAQ prompts and the recorded answers are checked
    Then the prompts explicitly demand the missing facts without accepting an incomplete answer
