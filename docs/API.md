# HTTP API reference

Base /api. JSON request objects and JSON responses except cover/audio. Send Authorization: Bearer TOKEN except health/login. Admin-only routes reject regular users. Successful operations normally return 200; errors return JSON error with 400, 401, 403, 404, 405, 409, 413, 429 or 500 as applicable. HEAD maps to GET. No pagination currently. Query tokens disabled by default.

| Method | Path (relative to /api) | Inputs / purpose |
|---|---|---|
| GET | /health | Public status |
| POST | /login | username,password; token,user |
| POST | /logout | Revoke current token |
| GET | /me | Current user |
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
| GET | /progress | Own progress |
| PUT,DELETE | /progress/{bid} | position,finished,updatedAt (epoch seconds); reset |
| POST | /sessions | sessions array; id,bookId,startedAt,endedAt,seconds,startPosition,endPosition,device |
| GET | /stats | days,tzOffset (minutes east of UTC) |
| GET,POST | /requests | Admin all=1 or own; create title,author,notes |
| PATCH | /requests/{rid} | Admin; status,adminNote |
| DELETE | /requests/{rid} | Own or admin |
| GET | /notifications | Admin; configured channels (email, sms, ntfy, pushover) |

Audio Range requests can return 206 with Content-Range or 416. All user-controlled values should be validated by clients; server validation is being expanded. This is a human-readable contract, not a complete machine-validated OpenAPI specification.