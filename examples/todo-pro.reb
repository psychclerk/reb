Rebol [
    Title: "Todo Pro -- menus, child windows, status bar, full GUI lifecycle"
]

; ---------- database: real Python sqlite3 module ----------
db: import "sqlite3"
conn: db/connect "todo-pro.db"
conn/execute "CREATE TABLE IF NOT EXISTS todos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task TEXT NOT NULL,
    done INTEGER DEFAULT 0)"
conn/commit

; ---------- state ----------
ids: copy []
details-win: none
details-ta: none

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

selected-id: func [] [
    idx: tasks/selected
    either idx >= 0 [
        return pick ids (idx + 1)
    ] [
        return none
    ]
]

say: func [msg] [
    statusbar_set_text sb msg
]

refresh: func [] [
    tasks/data: load-rows
    open-n: task-count 0
    done-n: task-count 1
    statusbar_set_text sb (rejoin [
        "open: " (form open-n) "    done: " (form done-n)
    ])
    total: open-n + done-n
    either total > 0 [
        progress_set pb (to-integer (done-n * 100 / total))
    ] [
        progress_set pb 0
    ]
]

; ---------- actions ----------
add-task: func [] [
    text: new-task/text
    either (length? text) > 0 [
        conn/execute "INSERT INTO todos (task, done) VALUES (?, 0)" (reduce [text])
        conn/commit
        new-task/text: ""
        refresh
    ] [
        say "type a task first"
    ]
]

complete-task: func [] [
    id: selected-id
    either none? id [
        say "select a task first"
    ] [
        conn/execute "UPDATE todos SET done = 1 WHERE id = ?" (reduce [id])
        conn/commit
        refresh
    ]
]

reopen-task: func [] [
    id: selected-id
    either none? id [
        say "select a task first"
    ] [
        conn/execute "UPDATE todos SET done = 0 WHERE id = ?" (reduce [id])
        conn/commit
        refresh
    ]
]

delete-task: func [] [
    id: selected-id
    either none? id [
        say "select a task first"
    ] [
        either (confirm "Delete" (rejoin ["Delete task #" (form id) "?"])) [
            conn/execute "DELETE FROM todos WHERE id = ?" (reduce [id])
            conn/commit
            refresh
        ] [
            say "delete cancelled"
        ]
    ]
]

; ---------- child window lifecycle ----------
show-details: func [id] [
    cur: conn/execute "SELECT task, done FROM todos WHERE id = ?" (reduce [id])
    row: cur/fetchone
    either none? row [
        window_close details-win
        details-win: none
    ] [
        mark: either (pick row 2) = 1 ["   [done]"] ["   [open]"]
        window_title details-win (rejoin ["Task #" (form id)])
        textarea_set details-ta (rejoin [(pick row 1) mark])
        window_show details-win
    ]
]

build-details: func [id] [
    details-win: window (rejoin ["Task #" (form id)]) 360 220
    window_center details-win
    sz: layout_vertical details-win
    layout_set_top details-win sz
    details-ta: textarea details-win "" ""
    layout_add sz details-ta
    details-close: button details-win "Close" (func [] [ window_close details-win ])
    layout_add sz details-close
    window_on_close details-win (func [] [ details-win: none ])
    show-details id
]

open-details: func [] [
    id: selected-id
    either none? id [
        message "Details" "Select a task first."
    ] [
        either none? details-win [
            build-details id
        ] [
            either (window_is_open details-win) [
                show-details id
            ] [
                build-details id
            ]
        ]
    ]
]

close-details: func [] [
    either none? details-win [
        say "details window not open"
    ] [
        window_close details-win
    ]
]

; ---------- GUI (VID): menus, widgets, status bar ----------
view [
    main-win: window "Todo Pro" 520x480
    menu "File" [
        item "Clear input" [ new-task/text: "" ]
        item "Hide window" [ window_hide main-win ]
        item "Show window" [ window_show main-win ]
        separator
        item "Exit" [ quit ]
    ]
    menu "Tasks" [
        item "Add" [ add-task ]
        item "Complete selected" [ complete-task ]
        item "Reopen selected" [ reopen-task ]
        item "Delete selected" [ delete-task ]
        separator
        item "Details..." [ open-details ]
        item "Close details" [ close-details ]
        item "Refresh" [ refresh ]
    ]
    menu "Help" [
        item "About" [
            message "About Todo Pro"
                   "Todo Pro -- reb dialect demo: menus, child windows, status bar, sqlite3."
        ]
    ]
    below
    tasks: table size 495x250 columns ["Id" "Task" "Status"]
    new-task: field "" size 495x30 on-enter [ add-task ]
    across
    button "Add" [ add-task ]
    button "Done" [ complete-task ]
    button "Reopen" [ reopen-task ]
    button "Delete" [ delete-task ]
    button "Details" [ open-details ]
    below
    pb: progress 0
    sb: statusbar 1
    do [ refresh ]
]
