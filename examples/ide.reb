Rebol [
    Title: "reb IDE -- code editor built on reb_gui"
]

; ==============================================================
; ide.reb - a pro IDE written in the reb dialect
; Run:  python reb.py examples/ide.reb
;
; Everything is reb: the dialect vocabulary, real Python modules
; (os, sys, re, subprocess) through import, and the reb_gui
; widget vocabulary (menus, tabs, splitters, Scintilla editor,
; list views, status bar, key bindings, dialogs).
; ==============================================================

; ---------- Python modules ----------
os: import "os"
sys: import "sys"
re: import "re"
subprocess: import "subprocess"

APP-NAME: "reb IDE"
VERSION: "1.0"

; ---------- global state ----------
win: none
sbar: none
notebook: none
file-table: none
nav-table: none
nav-filter: none
path-label: none
toolbar-panel: none
explorer-toolbar: none
main-panel: none
main-split: none
inner-split: none
left-panel: none
center-panel: none
current-dir: none
here: none
reb-py: none
recent-menu: none
find-dlg: none
find-needle: none
find-repl: none
find-status: none

open-tabs: copy []
active-index: -1
explorer-paths: copy []
nav-syms: copy []
nav-visible: copy []
history: copy []
history-index: -1

untitled-counter: 0
recent-files: copy []
MAX-RECENT: 10

last-needle: ""
last-find-pos: 0

; ---------- ANSI escape stripping ----------
; Child scripts may print terminal color codes; strip them so the
; output tabs read cleanly. \x1b etc. pass through the reb lexer
; untouched and are interpreted by the re engine.
ANSI-RE: re/compile "\x1b(?:\[[0-9;?]*[ -/]*[@-~]|[@-Z\-_])"

strip-ansi: func [s] [
    either any [none? s (s = "")] [""] [ANSI-RE/sub "" s]
]

; ---------- utilities ----------
read-text: func [path] [
    t: attempt [read path]
    either none? t [""] [t]
]

write-text: func [path text] [
    ; returns a two-element block: ok flag and error message
    res: attempt [write path text  true]
    either none? res [reduce [false "could not write file"]] [reduce [true ""]]
]

set-status: func [msg] [
    if not none? sbar [
        statusbar_set_text sbar msg 0
    ]
]

shq: func [s] [
    ; single-quote a string for POSIX shell commands
    rejoin [{"} (s/replace "^"" "\^"") {"}]
]

; ---------- script & interpreter folder ----------
here: to-string script-dir
REB-PY: os/path/normpath (os/path/join here ".." "reb.py")
current-dir: here

print rejoin ["IDE script folder: " here]
print rejoin ["Runner: " REB-PY]

; ---------- recent files ----------
recent-path: func [] [
    os/path/join here ".reb_ide_recent"
]

load-recent: func [] [
    recent-files: copy []
    txt: attempt [read recent-path]
    if none? txt [return none]
    foreach line (txt/split "^/") [
        s: line/strip
        if s <> "" [
            append recent-files s
        ]
        if (length? recent-files) >= MAX-RECENT [
            break
        ]
    ]
]

save-recent: func [] [
    txt: ""
    ; rp, not p: reb set-words and loop words are global, and a loop
    ; variable named p would clobber open-path's global 'p' while the
    ; recent list is saved
    foreach rp recent-files [
        txt: rejoin [txt rp "^/"]
    ]
    attempt [write recent-path txt]
]

add-recent: func [p] [
    p2: os/path/abspath (to-string p)
    filtered: copy []
    foreach x recent-files [
        if x <> p2 [
            append filtered x
        ]
    ]
    recent-files: copy []
    append recent-files p2
    foreach x filtered [
        append recent-files x
    ]
    while [(length? recent-files) > MAX-RECENT] [
        recent-files/pop
    ]
    save-recent
    rebuild-recent-menu
]

clear-recent: func [_m] [
    recent-files: copy []
    save-recent
    rebuild-recent-menu
    set-status "Recent files cleared"
]

make-recent-cb: func [p] [
    func [_m] [
        if not os/path/exists p [
            warning "File missing" (rejoin ["The file no longer exists:^/" p])
            return none
        ]
        open-path p
    ]
]

rebuild-recent-menu: func [] [
    if none? recent-menu [return none]
    menu_clear recent-menu
    either (length? recent-files) = 0 [
        menu_add recent-menu "(no recent files)" none
    ] [
        i: 0
        foreach rp recent-files [
            lbl: rejoin [(to-string (i + 1)) ".  " (os/path/basename rp)]
            menu_add recent-menu lbl (make-recent-cb rp)
            i: i + 1
        ]
        menu_add_separator recent-menu
        menu_add recent-menu "Clear recent files" (:clear-recent)
    ]
]

; ---------- tab helpers ----------
active-tab: func [] [
    if active-index < 0 [return none]
    if active-index >= (length? open-tabs) [return none]
    pick open-tabs (active-index + 1)
]

find-open-tab: func [p] [
    foreach t open-tabs [
        if not none? t/path [
            if (to-string t/path) = p [
                return t
            ]
        ]
    ]
    return none
]

next-untitled: func [] [
    untitled-counter: untitled-counter + 1
    rejoin ["untitled" (to-string untitled-counter)]
]

; ---------- tab management ----------
mark-modified: func [ed val] [
    foreach t open-tabs [
        if t/editor = ed [
            if not t/modified [
                t/modified: true
                update-tab-title t true
                update-status
            ]
            break
        ]
    ]
]

new-tab: func [path text] [
    name: next-untitled
    lang: "pylua"
    if not none? path [
        name: os/path/basename (to-string path)
        either any [name/endswith ".reb" name/endswith ".r"] [
            lang: "reb"
        ] [
            lang: "pylua"
        ]
    ]
    page: tabs_add notebook name
    psizer: layout_vertical page
    layout_set_top page psizer
    ed: editor page text "qbasic" lang "Consolas" 12
    editor_set_theme ed "qbasic"
    layout_add psizer ed 4 (true) 1
    editor_on_change ed (func [w val] [mark-modified w val])
    editor_on_cursor ed (func [w line col] [update-caret line col])

    t: dict []
    t/path: path
    t/name: name
    t/modified: false
    t/page: page
    t/editor: ed
    append open-tabs t

    active-index: (length? open-tabs) - 1
    tabs_select notebook active-index
    tabs_set_title notebook active-index name
    update-status
    refresh-navigator
    return t
]

close-tab: func [t] [
    idx: -1
    i: 0
    foreach x open-tabs [
        if x = t [
            idx: i
        ]
        i: i + 1
    ]
    if idx >= 0 [
        tabs_remove notebook idx
        open-tabs/pop (idx)
        if active-index >= (length? open-tabs) [
            active-index: (length? open-tabs) - 1
        ]
        update-status
        refresh-navigator
    ]
]

update-tab-title: func [t modified] [
    i: 0
    foreach x open-tabs [
        if x = t [
            lbl: t/name
            if modified [
                lbl: rejoin ["* " lbl]
            ]
            tabs_set_title notebook i lbl
        ]
        i: i + 1
    ]
]

; ---------- file operations ----------
open-path: func [path] [
    ; 'opened', not 'p': save-recent/rebuild-recent-menu loop over their
    ; recent list and would overwrite a global 'p' before the status
    ; message below reads it (the statusbar showed the wrong file name)
    opened: to-string path
    existing: find-open-tab opened
    if not none? existing [
        i: 0
        foreach t open-tabs [
            if t = existing [
                tabs_select notebook i
                active-index: i
            ]
            i: i + 1
        ]
        update-status
        refresh-navigator
        add-recent opened
        return none
    ]
    text: read-text opened
    new-tab opened text
    add-recent opened
    set-status (rejoin ["Opened " (os/path/basename opened)])
]

on-new: func [] [
    new-tab none ""
]

on-open: func [] [
    path: openfile "Open file" "reb (*.reb;*.txt)|*.reb;*.txt|All files (*.*)|*.*"
    if path = "" [return none]
    open-path path
]

on-save: func [] [
    t: active-tab
    if none? t [return none]
    if none? t/path [
        on-save-as
        return none
    ]
    text: editor_get_text t/editor
    res: write-text t/path text
    if not first res [
        error "Save failed" (second res)
        return none
    ]
    t/modified: false
    editor_set_modified t/editor (false)
    update-tab-title t false
    update-status
    add-recent t/path
    set-status (rejoin ["Saved " t/name])
]

on-save-as: func [] [
    t: active-tab
    if none? t [return none]
    path: savefile "Save as" "reb (*.reb;*.txt)|*.reb;*.txt|All files (*.*)|*.*"
    if path = "" [return none]
    t/path: path
    t/name: os/path/basename (to-string path)
    on-save
]

on-close-tab: func [] [
    t: active-tab
    if none? t [return none]
    if t/modified [
        ans: ask_yesno "Unsaved changes" (rejoin ["Save " t/name " before closing?"])
        if ans = "cancel" [return none]
        if ans = "yes" [
            on-save
        ]
    ]
    close-tab t
]

; ---------- main-window close handler ----------
on-close-main: func [w] [
    dirty: copy []
    foreach t open-tabs [
        if t/modified [
            append dirty t
        ]
    ]
    either (length? dirty) = 0 [
        w/destroy
        return none
    ] [
        names: ""
        i: 0
        foreach t dirty [
            either i > 0 [
                names: rejoin [names ", " t/name]
            ] [
                names: t/name
            ]
            i: i + 1
            if i >= 4 [
                names: rejoin [names ", ..."]
                break
            ]
        ]
        ans: ask_yesno "Unsaved changes"
            (rejoin ["These files have unsaved changes:^/^/" names "^/^/Save them before closing?"])
        if ans = "cancel" [return none]
        if ans = "yes" [
            foreach t dirty [
                i: 0
                foreach x open-tabs [
                    if x = t [
                        tabs_select notebook i
                        active-index: i
                    ]
                    i: i + 1
                ]
                on-save
            ]
        ]
        w/destroy
    ]
]

; ---------- run ----------
build-run-info: func [] [
    t: active-tab
    if none? t [return none]
    if none? t/path [return none]
    text: editor_get_text t/editor
    res: write-text t/path text
    if not first res [
        error "Run" (rejoin ["Could not save: " second res])
        return none
    ]
    if not os/path/exists REB-PY [
        error "Run" (rejoin ["Cannot find reb.py at " REB-PY])
        return none
    ]
    script-path: os/path/abspath (to-string t/path)
    run-info: dict []
    run-info/python: to-string sys/executable
    run-info/rebpy: os/path/abspath REB-PY
    run-info/script: script-path
    run-info/cwd: os/path/dirname script-path
    run-info/name: os/path/basename script-path
    return run-info
]

run-capture: func [cmd-str] [
    pipe: os/popen cmd-str
    out: pipe/read
    pipe/close
    out
]

add-output-tab: func [title out] [
    page: tabs_add notebook title
    psizer: layout_vertical page
    layout_set_top page psizer
    ed: editor page out "qbasic" "text" "Consolas" 12
    editor_set_theme ed "qbasic"
    editor_set_readonly ed (true)
    layout_add psizer ed 4 (true) 1

    t: dict []
    t/path: none
    t/name: title
    t/modified: false
    t/page: page
    t/editor: ed
    append open-tabs t

    active-index: (length? open-tabs) - 1
    tabs_select notebook active-index
]

on-run: func [btn] [
    run-info: build-run-info
    if none? run-info [return none]
    launched: false

    either sys/platform/startswith "win" [
        res: attempt [subprocess/Popen (rejoin [
            {cmd /c start "reb run" /D } (shq run-info/cwd)
            { cmd /k call } (shq run-info/python) " " (shq run-info/rebpy) " " (shq run-info/script)])]
        if not none? res [
            launched: true
        ]
    ] [
        either sys/platform = "darwin" [
            shell-cmd: rejoin ["cd " (shq run-info/cwd) " && " (shq run-info/python)
                " " (shq run-info/rebpy) " " (shq run-info/script)
                "; echo; echo '=== Script finished ==='"]
            e1: shell-cmd/replace "\" "\\"
            e2: e1/replace "^"" "\^""
            asc: rejoin ["tell application ^"Terminal^" to do script ^"" e2 "^""]
            res: attempt [subprocess/Popen (reduce ["osascript" "-e" asc])]
            if not none? res [
                launched: true
            ]
        ] [
            shell-cmd: rejoin ["cd " (shq run-info/cwd) " && " (shq run-info/python)
                " " (shq run-info/rebpy) " " (shq run-info/script)
                "; echo; echo '=== Script finished ==='; "
                "read -n 1 -s -r -p 'Press any key to close...'; echo"]
            terminals: reduce [
                reduce ["x-terminal-emulator" "-e" "bash" "-c" shell-cmd]
                reduce ["gnome-terminal" "--" "bash" "-c" shell-cmd]
                reduce ["konsole" "-e" "bash" "-c" shell-cmd]
                reduce ["xfce4-terminal" "-e" (rejoin ["bash -c " (shq shell-cmd)])]
                reduce ["mate-terminal" "-e" (rejoin ["bash -c " (shq shell-cmd)])]
                reduce ["tilix" "-e" "bash" "-c" shell-cmd]
                reduce ["kitty" "bash" "-c" shell-cmd]
                reduce ["alacritty" "-e" "bash" "-c" shell-cmd]
                reduce ["xterm" "-e" "bash" "-c" shell-cmd]
            ]
            foreach term terminals [
                res: attempt [subprocess/Popen term]
                if not none? res [
                    launched: true
                    break
                ]
            ]
        ]
    ]

    if not launched [
        out: run-capture (rejoin ["cd " (shq run-info/cwd) " && " (shq run-info/python)
            " " (shq run-info/rebpy) " " (shq run-info/script) " 2>&1"])
        out: strip-ansi out
        if (out/strip) = "" [
            out: "(no output)"
        ]
        info "Run output" out
        launched: true
    ]

    if launched [
        set-status (rejoin ["Running " run-info/name])
    ]
]

on-run-silent: func [btn] [
    run-info: build-run-info
    if none? run-info [return none]
    set-status (rejoin ["Running " run-info/name " (silent)..."])
    cmd: rejoin ["cd " (shq run-info/cwd) " && " (shq run-info/python)
        " " (shq run-info/rebpy) " " (shq run-info/script) " 2>&1"]
    res: attempt [run-capture cmd]
    either none? res [
        error "Run failed" "Could not run the script."
        set-status "Run failed"
    ] [
        out: strip-ansi res
        if (out/strip) = "" [
            out: "(Script finished successfully with no output)"
        ]
        add-output-tab (rejoin ["Output: " run-info/name]) out
        set-status (rejoin ["Finished running " run-info/name])
    ]
]

on-run-jit: func [btn] [
    run-info: build-run-info
    if none? run-info [return none]
    set-status (rejoin ["Running " run-info/name " (JIT)..."])
    cmd: rejoin ["cd " (shq run-info/cwd) " && " (shq run-info/python)
        " " (shq run-info/rebpy) " --jit " (shq run-info/script) " 2>&1"]
    res: attempt [run-capture cmd]
    either none? res [
        error "JIT run failed" "Could not run the script."
        set-status "JIT run failed"
    ] [
        out: strip-ansi res
        if (out/strip) = "" [
            out: "(Script finished successfully with no output)"
        ]
        add-output-tab (rejoin ["JIT Output: " run-info/name]) out
        set-status (rejoin ["Finished running " run-info/name " (JIT)"])
    ]
]

; ---------- find / replace dialog ----------
ensure-find-dialog: func [] [
    if not none? find-dlg [
        if window_is_open find-dlg [return none]
    ]
    find-dlg: window "Find / Replace" 440 240
    root: layout_vertical find-dlg
    layout_set_top find-dlg root

    row1: layout_horizontal
    layout_add row1 (label find-dlg "Find:") 4 (false) 0
    find-needle: entry find-dlg "" (last-needle)
    layout_add row1 find-needle 4 (true) 1
    layout_add root row1 4 (true) 0

    row2: layout_horizontal
    layout_add row2 (label find-dlg "Replace:") 4 (false) 0
    find-repl: entry find-dlg "" ""
    layout_add row2 find-repl 4 (true) 1
    layout_add root row2 4 (true) 0

    btn-row: layout_horizontal
    layout_add btn-row (button find-dlg "Find Next" (func [b] [do-find-next b])) 4 (false) 0
    layout_add btn-row (button find-dlg "Replace" (func [b] [do-replace b])) 4 (false) 0
    layout_add btn-row (button find-dlg "Replace All" (func [b] [do-replace-all b])) 4 (false) 0
    layout_add btn-row (button find-dlg "Close" (func [b] [do-close-find b])) 4 (false) 0
    layout_add root btn-row 4 (false) 0

    find-status: label find-dlg " "
    layout_add root find-status 4 (false) 0
    window_show find-dlg
]

do-find-next: func [btn] [
    t: active-tab
    if none? t [return none]
    needle: entry_get find-needle
    if needle = "" [
        label_text find-status "Enter a search string."
        return none
    ]
    last-needle: needle
    text: editor_get_text t/editor
    idx: text/find needle (last-find-pos)
    if idx < 0 [
        idx: text/find needle 0
    ]
    if idx < 0 [
        label_text find-status (rejoin ["Not found: " needle])
        return none
    ]
    line: (text/count "^/" 0 (idx)) + 1
    last-find-pos: idx + (length? needle)
    editor_find t/editor needle
    editor_goto_line t/editor line
    label_text find-status (rejoin ["Found at line " (to-string line)])
    set-status (rejoin ["Found " needle " at line " (to-string line)])
]

do-replace: func [btn] [
    t: active-tab
    if none? t [return none]
    needle: entry_get find-needle
    repl: entry_get find-repl
    if needle = "" [
        label_text find-status "Enter a search string."
        return none
    ]
    last-needle: needle
    text: editor_get_text t/editor
    new-text: replace text needle repl
    if new-text = text [
        label_text find-status (rejoin ["Not found: " needle])
        return none
    ]
    editor_set_text t/editor new-text
    idx: new-text/find needle (last-find-pos)
    if idx < 0 [
        idx: 0
    ]
    line: (new-text/count "^/" 0 (idx)) + 1
    last-find-pos: idx + (length? repl)
    editor_goto_line t/editor line
    label_text find-status (rejoin ["Replaced at line " (to-string line)])
]

do-replace-all: func [btn] [
    t: active-tab
    if none? t [return none]
    needle: entry_get find-needle
    repl: entry_get find-repl
    if needle = "" [
        label_text find-status "Enter a search string."
        return none
    ]
    last-needle: needle
    n: editor_replace_all t/editor needle repl
    either n = 0 [
        label_text find-status (rejoin ["Not found: " needle])
    ] [
        label_text find-status (rejoin [(to-string n) " replacements."])
        set-status (rejoin [(to-string n) " replacements made"])
    ]
]

do-close-find: func [btn] [
    if not none? find-dlg [
        if window_is_open find-dlg [
            window_close find-dlg
        ]
    ]
    find-dlg: none
]

show-find-dialog: func [] [
    ensure-find-dialog
    if not none? find-needle [
        entry_set find-needle last-needle
    ]
    if not none? find-dlg [
        if window_is_open find-dlg [
            window_show find-dlg
        ]
    ]
]

; ---------- file explorer ----------
do-refresh: func [path] [
    current-dir: path
    rows: copy []
    explorer-paths: copy []
    entries: attempt [os/listdir path]
    either none? entries [
        append/only rows reduce ["Error reading directory" "Error" ""]
    ] [
        dirs: copy []
        files: copy []
        ; loop word 'nm', not 'name': a loop word is a global set-word
        ; here and would clobber new-tab's global 'name' (the tab-title
        ; bug again)
        foreach nm entries [
            either nm/startswith "." [
                ; skip hidden
            ] [
                either nm = "__pycache__" [
                    ; skip
                ] [
                    full: os/path/join path nm
                    either os/path/isdir full [
                        append dirs nm
                    ] [
                        append files nm
                    ]
                ]
            ]
        ]
        sort dirs
        sort files
        foreach nm dirs [
            append explorer-paths (os/path/join path nm)
            append/only rows reduce [nm "File Folder" ""]
        ]
        foreach nm files [
            full: os/path/join path nm
            sz: attempt [os/path/getsize full]
            sz: either none? sz ["?"] [to-string sz]
            parts: os/path/splitext nm
            ext: pick parts 2
            type-str: either ext = "" ["File"] [rejoin [ext " File"]]
            append explorer-paths full
            append/only rows reduce [nm type-str sz]
        ]
    ]
    table_rows file-table rows
    label_text path-label (to-string current-dir)
]

navigate-to: func [path] [
    if not os/path/isdir path [return none]
    if history-index < ((length? history) - 1) [
        while [(length? history) > (history-index + 1)] [
            history/pop
        ]
    ]
    append history path
    history-index: (length? history) - 1
    do-refresh path
]

on-file-double-click: func [tbl idx] [
    if idx < 0 [return none]
    if idx >= (length? explorer-paths) [return none]
    path: pick explorer-paths (idx + 1)
    either os/path/isdir path [
        navigate-to path
    ] [
        open-path path
    ]
]

on-file-select: func [tbl idx] [
    ; no statusbar write: field 0 belongs to the active tab's file
    ; (update-status); writing the hovered explorer path here made the
    ; statusbar disagree with the code shown in the tab
]

on-back: func [] [
    if history-index > 0 [
        history-index: history-index - 1
        do-refresh (pick history (history-index + 1))
    ]
]

on-forward: func [] [
    if history-index < ((length? history) - 1) [
        history-index: history-index + 1
        do-refresh (pick history (history-index + 1))
    ]
]

on-up: func [] [
    parent-dir: os/path/dirname (to-string current-dir)
    if parent-dir <> "" [
        if parent-dir <> (to-string current-dir) [
            if os/path/isdir parent-dir [
                navigate-to parent-dir
            ]
        ]
    ]
]

on-home: func [] [
    navigate-to (to-string here)
]

on-refresh-explorer: func [] [
    do-refresh (to-string current-dir)
]

on-refresh-editor: func [btn] [
    t: active-tab
    either none? t [
        set-status "No active tab to refresh"
    ] [
        ed: t/editor
        text: editor_get_text ed
        cursor-str: editor_get_cursor ed
        was-modified: t/modified
        editor_set_text ed text
        if not was-modified [
            editor_set_modified ed (false)
            t/modified: false
            update-tab-title t false
        ]
        parts: cursor-str/split ":"
        if (length? parts) = 2 [
            editor_goto_line ed (to-integer (first parts))
        ]
        refresh-navigator
        set-status "Editor highlighting and navigator refreshed"
    ]
]

; ---------- function navigator ----------
NAV-RE: re/compile "(?i)^\s*([A-Za-z_][\w-]*)\s*:\s*(func\b|function\b|does\b|has\b|\[|\{)"

refresh-navigator: func [] [
    table_clear nav-table
    nav-syms: copy []
    nav-visible: copy []
    t: active-tab
    if none? t [
        table_rows nav-table []
        return none
    ]
    text: editor_get_text t/editor
    lines: text/split "^/"
    line-no: 0
    foreach line lines [
        line-no: line-no + 1
        m: NAV-RE/match line
        if not none? m [
            trimmed: trim line
            if (first trimmed) <> ";" [
                name: (m/group 1)
                head: (m/group 2)
                either any [head = "[" head = "{"] [
                    kind-str: "block"
                ] [
                    kind-str: "func"
                ]
                d: dict []
                d/name: name
                d/kind: kind-str
                d/line: line-no
                append nav-syms d
            ]
        ]
    ]
    flt: entry_get nav-filter
    flt: flt/lower
    rows-nav: copy []
    foreach s nav-syms [
        name-low: s/name/lower
        keep: false
        either flt = "" [
            keep: true
        ] [
            if (name-low/find flt) >= 0 [
                keep: true
            ]
        ]
        if keep [
            append nav-visible s
            append/only rows-nav reduce [s/name s/kind (to-string s/line)]
        ]
    ]
    table_rows nav-table rows-nav
]

on-nav-activate: func [tbl idx] [
    if idx < 0 [return none]
    if idx >= (length? nav-visible) [return none]
    item: pick nav-visible (idx + 1)
    t: active-tab
    if none? t [return none]
    editor_goto_line t/editor item/line
    set-status (rejoin ["Jumped to " item/name " at line " (to-string item/line)])
]

on-nav-filter-change: func [w val] [
    refresh-navigator
]

; ---------- status bar ----------
update-status: func [] [
    t: active-tab
    if none? t [
        statusbar_set_text sbar "No file" 0
        statusbar_set_text sbar "Ln 1, Col 1" 1
        statusbar_set_text sbar "" 2
        return none
    ]
    name: t/name
    if not none? t/path [
        name: to-string t/path
    ]
    mark: ""
    if t/modified [
        mark: " *"
    ]
    statusbar_set_text sbar (rejoin [name mark]) 0
    flag: "Saved"
    if t/modified [
        flag: "Modified"
    ]
    statusbar_set_text sbar flag 2
]

update-caret: func [line col] [
    if not none? sbar [
        statusbar_set_text sbar
            (rejoin ["Ln " (to-string line) ", Col " (to-string col)]) 1
    ]
]

on-notebook-change: func [nb index] [
    active-index: index
    update-status
    refresh-navigator
    t: active-tab
    if not none? t [
        cur: editor_get_cursor t/editor
        parts: cur/split ":"
        if (length? parts) = 2 [
            update-caret (to-integer (first parts)) (to-integer (second parts))
        ]
    ]
]

; ---------- menu actions ----------
menu-file-new: func [m] [on-new]
menu-file-open: func [m] [on-open]
menu-file-save: func [m] [on-save]
menu-file-save-as: func [m] [on-save-as]
menu-file-close: func [m] [on-close-tab]
menu-file-exit: func [m] [window_close win]
menu-edit-find: func [m] [show-find-dialog]

menu-view-light: func [m] [
    foreach t open-tabs [editor_set_theme t/editor "light"]
]
menu-view-dark: func [m] [
    foreach t open-tabs [editor_set_theme t/editor "dark"]
]
menu-view-monokai: func [m] [
    foreach t open-tabs [editor_set_theme t/editor "monokai"]
]
menu-view-qbasic: func [m] [
    foreach t open-tabs [editor_set_theme t/editor "qbasic"]
]
menu-view-fold-all: func [m] [
    t: active-tab
    if not none? t [editor_fold_all t/editor]
]
menu-view-unfold-all: func [m] [
    t: active-tab
    if not none? t [editor_unfold_all t/editor]
]
menu-view-refresh-files: func [m] [on-refresh-explorer]
menu-view-refresh-funcs: func [m] [refresh-navigator]
menu-run: func [m] [on-run none]
menu-run-jit: func [m] [on-run-jit none]

menu-about: func [m] [
    info "About"
        (rejoin [APP-NAME " " VERSION "^/^/A pro IDE for the reb dialect."
                 "^/Editor: Scintilla via reb_gui."])
]

; ================================================================
; BUILD THE UI
; ================================================================

win: window (rejoin [APP-NAME "  " VERSION]) 1280 820
window_min_size win 950 600
window_center win

; menu bar
mb: menubar win
fm: menubar_add mb "&File"
menu_add fm "&New^tCtrl+N" (:menu-file-new)
menu_add fm "&Open...^tCtrl+O" (:menu-file-open)
recent-menu: menu_add_submenu fm "Open &Recent"
menu_add_separator fm
menu_add fm "&Save^tCtrl+S" (:menu-file-save)
menu_add fm "Save &As...^tCtrl+Shift+S" (:menu-file-save-as)
menu_add_separator fm
menu_add fm "&Close Tab^tCtrl+W" (:menu-file-close)
menu_add_separator fm
menu_add fm "E&xit" (:menu-file-exit)

em: menubar_add mb "&Edit"
menu_add em "&Find / Replace...^tCtrl+F" (:menu-edit-find)

vm: menubar_add mb "&View"
menu_add vm "Theme: &Light" (:menu-view-light)
menu_add vm "Theme: &Dark" (:menu-view-dark)
menu_add vm "Theme: &Monokai" (:menu-view-monokai)
menu_add vm "Theme: &QBasic" (:menu-view-qbasic)
menu_add_separator vm
menu_add vm "Fold &All" (:menu-view-fold-all)
menu_add vm "&Unfold All" (:menu-view-unfold-all)
menu_add_separator vm
menu_add vm "Refresh &Files^tF5" (:menu-view-refresh-files)
menu_add vm "Refresh F&unctions^tF6" (:menu-view-refresh-funcs)

rm: menubar_add mb "&Run"
menu_add rm "&Run Script^tF9" (:menu-run)
menu_add rm "Run &JIT (compile + execute)^tCtrl+F9" (:menu-run-jit)

hm: menubar_add mb "&Help"
menu_add hm "&About" (:menu-about)

; main toolbar
toolbar-panel: panel win
tsizer: layout_horizontal toolbar-panel
layout_set_top toolbar-panel tsizer
layout_add tsizer (button toolbar-panel "New" (func [b] [on-new])) 2 (false) 0
layout_add tsizer (button toolbar-panel "Open" (func [b] [on-open])) 2 (false) 0
layout_add tsizer (button toolbar-panel "Save" (func [b] [on-save])) 2 (false) 0
layout_add tsizer (button toolbar-panel "Save As" (func [b] [on-save-as])) 2 (false) 0
layout_add tsizer (button toolbar-panel "Close Tab" (func [b] [on-close-tab])) 2 (false) 0
layout_add tsizer (toolbar_separator toolbar-panel) 2 (false) 0
layout_add tsizer (button toolbar-panel "Find/Replace" (func [b] [show-find-dialog])) 2 (false) 0
layout_add tsizer (button toolbar-panel "Run" (func [b] [on-run b])) 2 (false) 0
layout_add tsizer (button toolbar-panel "Run Silent" (func [b] [on-run-silent b])) 2 (false) 0
layout_add tsizer (button toolbar-panel "Run JIT" (func [b] [on-run-jit b])) 2 (false) 0
layout_add tsizer (toolbar_separator toolbar-panel) 2 (false) 0
layout_add tsizer (button toolbar-panel "Refresh" (func [b] [on-refresh-editor b])) 2 (false) 0

; body
main-panel: panel win
msizer: layout_vertical main-panel
layout_set_top main-panel msizer

main-split: splitter main-panel "vertical"
layout_add msizer main-split 4 (true) 1
splitter_min_size main-split 160

left-panel: panel main-split
lsizer: layout_vertical left-panel
layout_set_top left-panel lsizer

; explorer toolbar with compact navigation buttons
explorer-toolbar: panel left-panel
et-sizer: layout_horizontal explorer-toolbar
layout_set_top explorer-toolbar et-sizer

btn-back: button explorer-toolbar "<" (func [b] [on-back])
button_size btn-back 26 24
layout_add et-sizer btn-back 1 (false) 0

btn-fwd: button explorer-toolbar ">" (func [b] [on-forward])
button_size btn-fwd 26 24
layout_add et-sizer btn-fwd 1 (false) 0

btn-up: button explorer-toolbar "Up" (func [b] [on-up])
button_size btn-up 26 24
layout_add et-sizer btn-up 1 (false) 0

btn-home: button explorer-toolbar "Home" (func [b] [on-home])
button_size btn-home 26 24
layout_add et-sizer btn-home 1 (false) 0

btn-ref: button explorer-toolbar "Refresh" (func [b] [on-refresh-explorer])
button_size btn-ref 26 24
layout_add et-sizer btn-ref 1 (false) 0

layout_add lsizer explorer-toolbar 0 (false) 0

path-label: label left-panel (to-string current-dir)
label_bold path-label (true)
layout_add lsizer path-label 4 (false) 0

file-table: table left-panel (reduce ["Name" "Type" "Size"])
table_column_width file-table 0 200
table_column_width file-table 1 100
table_column_width file-table 2 80
layout_add lsizer file-table 4 (true) 1
table_on_double_click file-table (func [tbl idx] [on-file-double-click tbl idx])
table_on_select file-table (func [tbl idx] [on-file-select tbl idx])

center-panel: panel main-split
csizer: layout_vertical center-panel
layout_set_top center-panel csizer

inner-split: splitter center-panel "vertical"
layout_add csizer inner-split 4 (true) 1
splitter_min_size inner-split 160

nb-host: panel inner-split
nbsizer: layout_vertical nb-host
layout_set_top nb-host nbsizer

notebook: tabs nb-host
tabs_on_change notebook (func [nb index] [on-notebook-change nb index])
layout_add nbsizer notebook 4 (true) 1

nav-host: panel inner-split
rsizer: layout_vertical nav-host
layout_set_top nav-host rsizer

hdr: label nav-host "FUNCTIONS"
label_bold hdr (true)
layout_add rsizer hdr 4 (false) 0

nav-filter: entry nav-host "filter" ""
layout_add rsizer nav-filter 4 (true) 0
entry_on_change nav-filter (func [w val] [on-nav-filter-change w val])

nav-table: table nav-host (reduce ["Name" "Kind" "Line"])
layout_add rsizer nav-table 4 (true) 1
table_on_double_click nav-table (func [tbl idx] [on-nav-activate tbl idx])

splitter_split_vertical inner-split nb-host nav-host 820
splitter_split_vertical main-split left-panel center-panel 240

; status bar
sbar: statusbar win 3
statusbar_set_text sbar "No file" 0
statusbar_set_text sbar "Ln 1, Col 1" 1
statusbar_set_text sbar "" 2

; root layout
root: layout_vertical win
layout_set_top win root
layout_add root toolbar-panel 0 (false) 0
layout_add root main-panel 4 (true) 1

; keyboard shortcuts
bind win "KEY_SHORTCUT" "Ctrl+N" (func [e] [on-new])
bind win "KEY_SHORTCUT" "Ctrl+O" (func [e] [on-open])
bind win "KEY_SHORTCUT" "Ctrl+S" (func [e] [on-save])
bind win "KEY_SHORTCUT" "Ctrl+Shift+S" (func [e] [on-save-as])
bind win "KEY_SHORTCUT" "Ctrl+W" (func [e] [on-close-tab])
bind win "KEY_SHORTCUT" "Ctrl+F" (func [e] [show-find-dialog])
bind win "KEY_SHORTCUT" "F5" (func [e] [on-refresh-explorer])
bind win "KEY_SHORTCUT" "F6" (func [e] [refresh-navigator])
bind win "KEY_SHORTCUT" "F9" (func [e] [on-run none])
bind win "KEY_SHORTCUT" "Ctrl+F9" (func [e] [on-run-jit none])

; load recent files and rebuild the menu
load-recent
rebuild-recent-menu

; initial fill
do-refresh (to-string here)

starter: {
# reb IDE pro
# Scintilla editor with code highlighting
# and completion.

demo: func [x] [
    return x * 2
]
}

new-tab none starter
refresh-navigator
update-status

; close handler (X button, Alt+F4, taskbar)
window_on_close win (func [w] [on-close-main w])

mainloop
