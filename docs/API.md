# HTTP API reference

Base /api. JSON request objects and JSON responses except cover/audio. Send Authorization: Bearer TOKEN except health/login. Admin-only routes reject regular users. Successful operations normally return 200; errors return JSON error with 400, 401, 403, 404, 405, 409, 413, 429 or 500 as applicable. HEAD maps to GET. No pagination currently. Query tokens disabled by default. Tokens renew while used: valid until TOKEN_TTL_SECONDS (default 30 days) without use, never beyond TOKEN_MAX_AGE_SECONDS (default 180 days).

| Method | Path (relative to /api) | Inputs / purpose |
|---|---|---|
| GET | /health | Public status; version |
| POST | /login | username,password; token,user |
| POST | /logout | Revoke current token |
| GET | /me | Current user |
| DELETE | /me | password; deletes own account and all its data. 400 wrong password, 409 if last administrator |
| POST | /me/password | currentPassword,newPassword; replacement token |
| GET,POST | /users | Admin; list or username,password,isAdmin |
| DELETE | /users/{uid} | Admin; cannot delete self |
| POST | /users/{uid}/password | Admin; password |
| GET | /books | q,sort (title/author/narrator/duration/added),order |
| GET | /books/{bid} | Book detail including tracks and chapters |
| GET | /books/{bid}/cover | Image |
| GET | /books/{bid}/tracks/{track} | Track index optionally with extension; byte ranges |
| GET,POST | /scan | Admin; status or initiate scan |
| GET | /favorites | Book IDs |
| PUT,DELETE | /favorites/{bid} | Add/remove |
| GET,POST | /collections | List or name,description,bookIds |
| PATCH,DELETE | /collections/{cid} | Edit/delete own collection |
| PUT,DELETE | /collections/{cid}/books/{bid} | Add/remove |
| GET,POST | /bookmarks | Optional bookId filter; create bookId,position,title,note |
| PATCH,DELETE | /bookmarks/{bmid} | Edit/delete own bookmark |
| GET | /progress | Own progress: bookId,position,finished,updatedAt,dismissed |
| PUT,DELETE | /progress/{bid} | position,finished,updatedAt (epoch seconds),dismissed; reset. An applied unfinished→finished change records a completion |
| DELETE | /completions/{bid} | Remove own most recent completion of a book ("mark as not finished") |
| POST | /sessions | sessions array; id,bookId,startedAt,endedAt,seconds,startPosition,endPosition,device |
| GET | /sessions | tzOffset, optional year and month (1-12); own sessions newest first (max 5000) |
| GET | /stats | days,tzOffset (minutes east of UTC, ±840); includes completedLast7/30/365, completedThisYear, completedByYear, completions, sessionYears |
| GET | /capabilities | Optional features: recommendations, ask (AI on), bookLookup |
| GET | /recommendations | "Up next for you": source (ai/rules), generatedAt, items of bookId,reason,kind (series/author/narrator/genre/new/library) and, when AI is on, an optional blurb (one-line description of the book). Cached per user until their listening, favorites, dismissals or the library change, or 24 h |
| POST | /recommendations/ask | One conversation turn. prompt (1–300 characters); optional history (last 6 of role user/assistant, content ≤ 500 chars; send each answer's turnSummary as the assistant content), seenBookIds, seenTitles (not suggested again). Returns source, reply (model, checked; may be null), note (server-written, e.g. no books by a requested author; may be null), onShelf of bookId,reason, notOnShelf of title,author,reason,openLibraryKey, followUps (≤ 3 quick replies), turnSummary. 503 when AI is off, 429 over AI_ASK_PER_HOUR |
| POST,DELETE | /recommendations/{bid}/dismiss | "Not interested": hide a book from recommendations for 30 days, or undo |
| GET,POST | /requests | Admin all=1 or own; create title,author,notes |
| PATCH | /requests/{rid} | Admin; status,adminNote |
| DELETE | /requests/{rid} | Own or admin |
| GET | /notifications | Admin; configured channels (email, sms, ntfy, pushover) |

Recommendation answers are validated by the server: on-shelf picks are always real, unread library books, and off-shelf suggestions are only returned after Open Library confirms them (see RECOMMENDATIONS.md). If the model is slow or unavailable, rule-based picks are returned with source "rules".

Audio Range requests can return 206 with Content-Range or 416. All user-controlled values should be validated by clients; server validation is being expanded. This is a human-readable contract, not a complete machine-validated OpenAPI specification.