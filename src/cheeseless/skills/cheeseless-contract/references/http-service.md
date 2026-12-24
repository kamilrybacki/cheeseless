# Example: an HTTP service

> I need a small service where people can leave notes: write one, read them, delete one. No database.

## What was asked

1. Notes get the ids 1, 2, 3 and so on, and the id of a deleted note is not used again. Right?
2. A note that does not exist is a 404 with `{"error": "not found"}`. Right?
3. A note without a text is a 400, and nothing is kept. Right?
4. Everything is gone after a restart. Is that good enough?

Four times yes. JSON can be written in many ways, so its spacing was left open without asking.

## spec.md

```markdown
# Notes

`python3 notes.py PORT` serves HTTP on 127.0.0.1 and keeps notes in memory.

| Request | Answer |
| --- | --- |
| `POST /notes` with `{"text": "milk"}` | 201 and the note, `{"id": 1, "text": "milk"}` |
| `GET /notes` | 200 and a list of all notes, the oldest first |
| `GET /notes/1` | 200 and the note |
| `DELETE /notes/1` | 204 and no body |

- The first note has the id 1, and each one after it the next number. A number is not used again, not even
  when its note was deleted.
- A text is a string with something in it other than white space. It comes back as it was sent, in any
  language.
- A POST without such a text, or with a body that is not JSON: 400 and `{"error": "no text"}`. Nothing is
  kept, and no number is used up.
- A note that is not there, and any other path: 404 and `{"error": "not found"}`.

Bodies are JSON in UTF-8. The order of the keys and the spaces between them are free.

## The command that the tests use

`python3 try_notes.py` starts `notes.py` on a free port, sends it the requests from stdin over HTTP, one
after the other, prints a line for each answer, stops the service and ends with exit code 0. It knows
nothing about notes: it prints what the service answers.

A request is the method, a space and the path. After another space comes the body, if there is one, and it
is sent as it stands. An answer is the status, and after a space the body, if there is one:

    POST /notes {"text": "milk"}
    DELETE /notes/1
    GET /notes/1

prints

    201 {"id": 1, "text": "milk"}
    204
    404 {"error": "not found"}

## Open, and not tested

- Requests at the same time.
- Methods other than those in the table.
```

## criteria.yaml

```yaml
task: notes-service
run: [python3, try_notes.py]
criteria:
  - id: keep
    description: A note that was posted gets an id and can be read again, in any language.
  - id: list
    description: GET /notes lists all notes, the oldest first, and is an empty list when there are none.
  - id: ids
    description: Ids count up from 1, and the id of a deleted note is not used again.
  - id: delete
    description: A deleted note is gone, and deleting it again is a 404.
  - id: no-text
    description: A POST without a usable text is a 400 and leaves no trace.
  - id: not-found
    description: Notes and paths that do not exist are a 404.
```

## Why it looks like this

- One start sends several requests, because the next start knows nothing of the notes. That is what
  `try_notes.py` is for.
- The spec describes `try_notes.py` as exactly as the service. Here the coder writes both, since no
  criterion is marked `regression: true`.
- "It knows nothing about notes" is there so that the rules end up in `notes.py`. The review checks that.
