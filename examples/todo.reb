Rebol [
    Title: "Todo — reb dialect + sqlite3 + VID"
]

; ---------- database: real Python sqlite3 module ----------
db: import "sqlite3"
conn: db/connect "todo.db"
conn/execute "CREATE TABLE IF NOT EXISTS todos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task TEXT NOT NULL,
    done INTEGER DEFAULT 0)"
conn/commit

ids: copy []

; ---------- data helpers ----------
task-count: func [done] [
    cur: conn/execute "SELECT COUNT(*) FROM todos WHERE done = ?" (reduce [done])
    row: cur/fetchone
    return pick row 1
]

load-rows: func [] [
    cur: conn/execute "SELECT id, task, done FROM todos ORDER BY id"
    rows: cur/fetchall
    ids: copy []
    out: copy []
    foreach row rows [
        append ids (pick row 1)
        mark: either (pick row 3) = 1 ["[x]"] ["[ ]"]
        put out reduce [(pick row 1) (pick row 2) mark]
    ]
    return out
]

refresh: func [] [
    table_rows tasks (load-rows)
    label_text status rejoin [
        "open: " (task-count 0) "    done: " (task-count 1)
    ]
]

; ---------- actions (wired to buttons) ----------
add-task: func [] [
    text: entry_get new-task
    either (length? text) > 0 [
        conn/execute "INSERT INTO todos (task, done) VALUES (?, 0)" (reduce [text])
        conn/commit
        entry_set new-task ""
        refresh
    ] [
        label_text status "type a task first"
    ]
]

selected-id: func [] [
    idx: table_selected tasks
    either idx >= 0 [
        return pick ids (idx + 1)
    ] [
        return none
    ]
]

complete-task: func [] [
    id: selected-id
    either none? id [
        label_text status "select a task first"
    ] [
        conn/execute "UPDATE todos SET done = 1 WHERE id = ?" (reduce [id])
        conn/commit
        refresh
    ]
]

reopen-task: func [] [
    id: selected-id
    either none? id [
        label_text status "select a task first"
    ] [
        conn/execute "UPDATE todos SET done = 0 WHERE id = ?" (reduce [id])
        conn/commit
        refresh
    ]
]

delete-task: func [] [
    id: selected-id
    either none? id [
        label_text status "select a task first"
    ] [
        conn/execute "DELETE FROM todos WHERE id = ?" (reduce [id])
        conn/commit
        refresh
    ]
]

; ---------- GUI (VID) ----------
view [
    window "Todo" 470x420
    text "Todos — reb dialect + sqlite3"
    below
    tasks: table size 445x240 columns ["Id" "Task" "Status"]
    new-task: field "" size 445x30
    across
    button "Add" [ add-task ]
    button "Done" [ complete-task ]
    button "Reopen" [ reopen-task ]
    button "Delete" [ delete-task ]
    below
    status: text ""
    do [ refresh ]
]
