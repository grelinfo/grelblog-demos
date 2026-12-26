# Spec: Lost, doubled, unseen

The contract for the three posts. Every claim a post makes is a rule here, and every rule has a test (`tests/`, the test name ends with the rule id). A claim without a rule does not go in a post. A rule without a test is not done.

The demo is a small family meal planner, generic and written from scratch: a weekly plan with lunch and dinner slots, meals added to the week's plan, and an email to the family when someone finishes the week's plan. Email goes to a stub SMTP server that can be made slow, down, or lose its answer. Nothing is copied from Loïc's real app.

Stack: FastAPI, grelmicro (`Outbox`, `Tasks`, `PostgresProvider`), asyncpg, Postgres 17 in Podman for every test that claims a database behavior.

## Part 1: Why can FastAPI BackgroundTasks lose emails?

Step files: `steps/1_inline.py` (sending inside the request), `steps/2_background_tasks.py` (before), `steps/3_outbox.py` (after).

| Id | Rule | Test |
|---|---|---|
| P1-R01 | With a slow SMTP server, sending inside the request makes finishing the plan wait for SMTP, once per family member, one after the other. | `test_inline_send_waits_for_smtp_P1_R01` |
| P1-R02 | With `BackgroundTasks`, finishing the plan answers 200 before the email is sent. | `test_background_task_answers_before_sending_P1_R02` |
| P1-R03 | With `BackgroundTasks`, stopping the process after the 200 and before the send loses the email: no email, no record of it. | `test_background_task_lost_on_stop_P1_R03` |
| P1-R04 | With the outbox, the finished plan and the email message commit together. A rollback leaves neither. | `test_rollback_leaves_no_email_P1_R04` |
| P1-R05 | With the outbox, stopping the process after the 200 and before the send does not lose the email: the next process sends it. | `test_outbox_survives_stop_P1_R05` |
| P1-R06 | With the outbox, an SMTP outage is retried with backoff until SMTP is back. | `test_outbox_retries_until_smtp_is_back_P1_R06` |
| P1-R07 | After the configured attempts, a message moves to the dead-letter state and stops blocking the others. | `test_dead_letter_after_max_attempts_P1_R07` |
| P1-R08 | Delivery is at least once: if SMTP took the mail and the process dies before the message is marked done, the next process sends it again. | `test_crash_after_send_sends_twice_P1_R08` |
| P1-R12 | By default, a delivered message is deleted from the outbox. | `test_delivered_message_is_deleted_P1_R12` |
| P1-R13 | Finishing a plan stages one message per family member, in the same transaction. A recipient that fails is retried alone: the others are sent once. | `test_one_message_per_person_P1_R13` |
| P1-R14 | Finishing a plan that is already finished queues no new emails, sent again in sequence or five at once. | `test_finishing_twice_sends_once_P1_R14` |
| P1-R15 | With `BackgroundTasks`, the sends run one after the other: a failed send skips the ones after it. | `test_background_failure_skips_the_rest_P1_R15` |
| P1-R10 | A graceful stop (SIGTERM) waits for a running background task, so the email is sent. A stop that times out, as a deploy does when SIGTERM takes too long, kills the process and loses the email. | `test_graceful_stop_waits_but_a_stop_timeout_loses_it_P1_R10` |
| P1-R11 | With the outbox, a stop that times out loses nothing: the next process sends the email. | `test_outbox_survives_a_stop_timeout_P1_R11` |
| P1-R09 | The message stores the intent (template and parameters), not the rendered email. | `test_message_stores_intent_not_body_P1_R09` |

## Part 2: Why can a FastAPI retry add a meal twice?

Step files: `steps/4_add_meal_first.py` (the first version, no key) and `steps/4_add_meal.py`.

| Id | Rule | Test |
|---|---|---|
| P2-R01 | Setting a slot (date, lunch or dinner) twice leaves one slot: a natural key makes it a state. | `test_setting_a_slot_twice_keeps_one_P2_R01` |
| P2-R02 | Without an `Idempotency-Key`, the same `POST` sent twice adds the meal twice: the first version, and the middleware lets a request without the header through. | `test_without_a_key_adds_twice_P2_R02` |
| P2-R03 | With grelmicro `IdempotentRequests`, the same key sent twice adds the meal once. The retry gets the first answer, marked `Idempotent-Replayed: true`. | `test_same_key_replays_the_answer_P2_R03` |
| P2-R04 | The same key sent from ten connections at the same time adds the meal once. A duplicate still in flight gets `409` at once, the others get the same meal id, and a retry after the `409` replays it. | `test_same_key_at_once_adds_once_P2_R04` |
| P2-R05 | With `fingerprint_body=True`, the same key with another meal is refused with a 422. | `test_same_key_other_meal_refused_P2_R05` |
| P2-R07 | The meal and the stored answer commit in one Postgres transaction (`IdempotentRequests(postgres, key=route_scoped)` and `TransactionConnection`). An error after the write rolls both back, so the retry adds the meal once. | `test_crash_after_the_write_adds_once_P2_R07` |
| P2-R09 | Two replicas in production share the stored answers in the same Postgres, with no other setup: the same key sent to both at once adds the meal once. A duplicate still in flight gets `409`, and its retry replays the answer. | `test_two_replicas_add_once_P2_R09` |
| P2-R08 | A new tap sends a new key, so the same recipe can be added twice on purpose. | `test_new_tap_adds_another_meal_P2_R08` |

## Part 3: Why did my change disappear?

Step files: `steps/5_change_meal_first.py` (the first version, the last change wins) and `steps/5_change_meal.py`.

| Id | Rule | Test |
|---|---|---|
| P3-R01 | First version: two different changes to the same meal both get `200`, and only the last one is left. | `test_the_last_change_wins_P3_R01` |
| P3-R02 | With `ConditionalRequests` and `check_precondition`, a change that carries an old version gets `412` and saves nothing. | `test_an_old_version_is_refused_P3_R02` |
| P3-R03 | After a `412`, reading the plan again gives the other person's change and its version, and a change with that version is saved. | `test_read_again_then_change_P3_R03` |
| P3-R04 | Ten changes with the same version, sent at once to two replicas in production: one is saved, nine get `412`. | `test_ten_changes_at_once_keep_one_P3_R04` |
| P3-R05 | A change without a version gets `428` and saves nothing. | `test_a_change_without_a_version_is_refused_P3_R05` |
| P3-R06 | If the answer is lost and the phone sends the same change again with the same `Idempotency-Key`, it gets the first answer and changes nothing. Another person's old version still gets `412`. | `test_a_retry_gets_the_first_answer_P3_R06` |
| P3-R07 | A change to one meal does not block a change to another. | `test_another_meal_is_not_blocked_P3_R07` |
| P3-R08 | A change to a meal deleted in the meantime gets `404`. | `test_a_deleted_meal_is_refused_P3_R08` |
| P3-R09 | With `require=False`, a change without a version is saved, and an old version is still refused. | `test_older_apps_can_be_let_through_P3_R09` |
| P3-R10 | Without the row lock, two changes that read the version at the same moment are both saved, and one is lost. | `test_without_the_lock_a_change_is_lost_P3_R10` |
| P3-R11 | A version without quotes in `If-Match` gets `412`, even if the number is right. | `test_a_version_without_quotes_is_refused_P3_R11` |
| P3-R12 | The answer to a change carries the new version, and the next change from the same phone needs it. | `test_the_answer_gives_the_next_version_P3_R12` |
| P3-R13 | Adding meals at once keeps them all, and `likes = likes + 1` counts every tap, both without a version. | `test_adding_and_counting_need_no_version_P3_R13` |
| P3-R14 | The `ETag` header of an answer is not the version: sent back in `If-Match`, it gets `412`. | `test_the_etag_header_is_not_the_version_P3_R14` |

## Not claimed

- Exactly once delivery. The database effect can be exactly once (one row, one queued message), the external send cannot. The posts keep the two apart.
- Merging. The server refuses the second change, a person decides.
- That an `ETag` header can carry the version. A list has one `ETag` for all its meals, and a proxy that compresses answers can mark it weak, which never matches `If-Match`. So each meal carries its version in the JSON, and the phone writes the `If-Match` header from it.
- That nothing can skip the check. `If-Match: *` passes for any meal that exists.
- Ordering. grelmicro's outbox does not order messages in this version.

## grelmicro gaps found

Collected while building, reported to Loïc as candidate issues. Not fixed here.

- grelmicro's docs pages `/outbox/` and `/idempotency/` serve a redirect page that points to itself. Cause: `mkdocs.yml` maps `outbox.md: outbox/index.md` and `idempotency.md: idempotency/index.md`, both of which build to the same URL with directory URLs, so the redirect stub overwrites the real page. Subpages (`/outbox/producer/`) work.
- The outbox has no backlog gauge, so the post's alert rules cannot see a stopped relay. Comparing the rates of published, delivered and dead-lettered also misses a relay that stops while no new email comes in.
- The outbox has a Postgres and a memory backend, no SQLite. The rest of grelmicro (locks, tasks, cache) runs on SQLite, so a one-container app on day one cannot use the outbox without Postgres.
