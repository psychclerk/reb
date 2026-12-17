Rebol [
    Title: "reb IDE (VID edition) -- the whole UI declared in view []"
]

; ==============================================================
; ide2.reb - the same pro IDE as ide.reb, but the main window
; is declared declaratively with the VID dialect:
;
;     view [ window ... menu ... panel [...] splitter [...] ... ]
;
; Only dynamic pieces (tab pages, the find/replace dialog) are
; still built imperatively with gui calls.
; Run:  python reb.py examples/ide2.reb
; ==============================================================

; ---------- Python modules ----------
os: import "os"
sys: import "sys"
re: import "re"
subprocess: import "subprocess"

APP-NAME: "reb IDE"
VERSION: "1.0"

; ---------- global state ----------
sbar: none
notebook: none
file-table: none
nav-table: none
nav-filter: none
path-label: none
main-split: none
inner-split: none
current-dir: none
here: none
REB-PY: none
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
        statusbar/set-text sbar msg 0
    ]
]

shq: func [s] [
    ; quote a string for shell command lines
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
    menu/clear recent-menu
    either (length? recent-files) = 0 [
        menu/add recent-menu "(no recent files)" none
    ] [
        i: 0
        foreach rp recent-files [
            lbl: rejoin [(to-string (i + 1)) ".  " (os/path/basename rp)]
            menu/add recent-menu lbl (make-recent-cb rp)
            i: i + 1
        ]
        menu/add-separator recent-menu
        menu/add recent-menu "Clear recent files" (:clear-recent)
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
    lang: "text"
    if not none? path [
        name: os/path/basename (to-string path)
        either any [name/endswith ".reb" name/endswith ".r"] [
            lang: "reb"
        ] [
            lang: "text"
        ]
    ]
    page: tabs/add notebook name
    psizer: layout/vertical page
    layout/set-top page psizer
    ed: editor page text "light" lang "Courier New" 12
    editor/set-theme ed "light"
    layout/add psizer ed 4 (true) 1
    editor/on-change ed (func [w val] [mark-modified w val])
    editor/on-cursor ed (func [w line col] [update-caret line col])

    t: dict []
    t/path: path
    t/name: name
    t/modified: false
    t/page: page
    t/editor: ed
    append open-tabs t

    active-index: (length? open-tabs) - 1
    ; set the title before tabs/select: the page-changed event fires
    ; synchronously and refresh-navigator clobbers the global 'name'
    tabs/set-title notebook active-index name
    tabs/select notebook active-index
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
        tabs/remove notebook idx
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
            tabs/set-title notebook i lbl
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
                tabs/select notebook i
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
    text: editor/get-text t/editor
    res: write-text t/path text
    if not first res [
        error "Save failed" (second res)
        return none
    ]
    t/modified: false
    editor/set-modified t/editor (false)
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
        ans: ask/yesno "Unsaved changes" (rejoin ["Save " t/name " before closing?"])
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
        ans: ask/yesno "Unsaved changes"
            (rejoin ["These files have unsaved changes:^/^/" names "^/^/Save them before closing?"])
        if ans = "cancel" [return none]
        if ans = "yes" [
            foreach t dirty [
                i: 0
                foreach x open-tabs [
                    if x = t [
                        tabs/select notebook i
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
    text: editor/get-text t/editor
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
    page: tabs/add notebook title
    psizer: layout/vertical page
    layout/set-top page psizer
    ed: editor page out "light" "text" "Courier New" 12
    editor/set-theme ed "light"
    editor/set-readonly ed (true)
    layout/add psizer ed 4 (true) 1

    t: dict []
    t/path: none
    t/name: title
    t/modified: false
    t/page: page
    t/editor: ed
    append open-tabs t

    active-index: (length? open-tabs) - 1
    tabs/select notebook active-index
]

on-run: func [] [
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

on-run-silent: func [] [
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

on-run-jit: func [] [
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

; ---------- find / replace dialog (dynamic popup, built imperatively) ----------
ensure-find-dialog: func [] [
    if not none? find-dlg [
        if window/is-open find-dlg [return none]
    ]
    find-dlg: window "Find / Replace" 440 240
    root: layout/vertical find-dlg
    layout/set-top find-dlg root

    row1: layout/horizontal
    layout/add row1 (label find-dlg "Find:") 4 (false) 0
    find-needle: entry find-dlg "" (last-needle)
    layout/add row1 find-needle 4 (true) 1
    layout/add root row1 4 (true) 0

    row2: layout/horizontal
    layout/add row2 (label find-dlg "Replace:") 4 (false) 0
    find-repl: entry find-dlg "" ""
    layout/add row2 find-repl 4 (true) 1
    layout/add root row2 4 (true) 0

    btn-row: layout/horizontal
    layout/add btn-row (button find-dlg "Find Next" (func [b] [do-find-next b])) 4 (false) 0
    layout/add btn-row (button find-dlg "Replace" (func [b] [do-replace b])) 4 (false) 0
    layout/add btn-row (button find-dlg "Replace All" (func [b] [do-replace-all b])) 4 (false) 0
    layout/add btn-row (button find-dlg "Close" (func [b] [do-close-find b])) 4 (false) 0
    layout/add root btn-row 4 (false) 0

    find-status: label find-dlg " "
    layout/add root find-status 4 (false) 0
    ; size the dialog to its content so the last button is fully
    ; visible at any DPI scale (a fixed size clipped it to a slit)
    window/fit find-dlg
    window/show find-dlg
]

do-find-next: func [btn] [
    t: active-tab
    if none? t [return none]
    needle: entry/get find-needle
    if needle = "" [
        label/text find-status "Enter a search string."
        return none
    ]
    last-needle: needle
    text: editor/get-text t/editor
    idx: text/find needle (last-find-pos)
    if idx < 0 [
        idx: text/find needle 0
    ]
    if idx < 0 [
        label/text find-status (rejoin ["Not found: " needle])
        return none
    ]
    line: (text/count "^/" 0 (idx)) + 1
    last-find-pos: idx + (length? needle)
    editor/find t/editor needle
    editor/goto-line t/editor line
    label/text find-status (rejoin ["Found at line " (to-string line)])
    set-status (rejoin ["Found " needle " at line " (to-string line)])
]

do-replace: func [btn] [
    t: active-tab
    if none? t [return none]
    needle: entry/get find-needle
    repl: entry/get find-repl
    if needle = "" [
        label/text find-status "Enter a search string."
        return none
    ]
    last-needle: needle
    text: editor/get-text t/editor
    new-text: replace text needle repl
    if new-text = text [
        label/text find-status (rejoin ["Not found: " needle])
        return none
    ]
    editor/set-text t/editor new-text
    idx: new-text/find needle (last-find-pos)
    if idx < 0 [
        idx: 0
    ]
    line: (new-text/count "^/" 0 (idx)) + 1
    last-find-pos: idx + (length? repl)
    editor/goto-line t/editor line
    label/text find-status (rejoin ["Replaced at line " (to-string line)])
]

do-replace-all: func [btn] [
    t: active-tab
    if none? t [return none]
    needle: entry/get find-needle
    repl: entry/get find-repl
    if needle = "" [
        label/text find-status "Enter a search string."
        return none
    ]
    last-needle: needle
    n: editor/replace-all t/editor needle repl
    either n = 0 [
        label/text find-status (rejoin ["Not found: " needle])
    ] [
        label/text find-status (rejoin [(to-string n) " replacements."])
        set-status (rejoin [(to-string n) " replacements made"])
    ]
]

do-close-find: func [btn] [
    if not none? find-dlg [
        if window/is-open find-dlg [
            window/close find-dlg
        ]
    ]
    find-dlg: none
]

show-find-dialog: func [] [
    ensure-find-dialog
    if not none? find-needle [
        entry/set find-needle last-needle
    ]
    if not none? find-dlg [
        if window/is-open find-dlg [
            window/show find-dlg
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
        append/only rows reduce ["Error reading directory"]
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
            append/only rows reduce [nm]
        ]
        foreach nm files [
            append explorer-paths (os/path/join path nm)
            append/only rows reduce [nm]
        ]
    ]
    table/rows file-table rows
    label/text path-label (to-string current-dir)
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

on-refresh-editor: func [] [
    t: active-tab
    either none? t [
        set-status "No active tab to refresh"
    ] [
        ed: t/editor
        text: editor/get-text ed
        cursor-str: editor/get-cursor ed
        was-modified: t/modified
        editor/set-text ed text
        if not was-modified [
            editor/set-modified ed (false)
            t/modified: false
            update-tab-title t false
        ]
        parts: cursor-str/split ":"
        if (length? parts) = 2 [
            editor/goto-line ed (to-integer (first parts))
        ]
        refresh-navigator
        set-status "Editor highlighting and navigator refreshed"
    ]
]

; ---------- function navigator ----------
NAV-RE: re/compile "(?i)^\s*([A-Za-z_][\w-]*)\s*:\s*(func\b|function\b|does\b|has\b|\[|\{)"

refresh-navigator: func [] [
    table/clear nav-table
    nav-syms: copy []
    nav-visible: copy []
    t: active-tab
    if none? t [
        table/rows nav-table []
        return none
    ]
    text: editor/get-text t/editor
    lines: text/split "^/"
    line-no: 0
    foreach line lines [
        line-no: line-no + 1
        m: NAV-RE/match line
        if not none? m [
            trimmed: trim line
            if (first trimmed) <> ";" [
                sym-name: (m/group 1)
                head: (m/group 2)
                either any [head = "[" head = "{"] [
                    kind-str: "block"
                ] [
                    kind-str: "func"
                ]
                d: dict []
                d/name: sym-name
                d/kind: kind-str
                d/line: line-no
                append nav-syms d
            ]
        ]
    ]
    flt: entry/get nav-filter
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
    table/rows nav-table rows-nav
]

on-nav-activate: func [tbl idx] [
    if idx < 0 [return none]
    if idx >= (length? nav-visible) [return none]
    item: pick nav-visible (idx + 1)
    t: active-tab
    if none? t [return none]
    editor/goto-line t/editor item/line
    set-status (rejoin ["Jumped to " item/name " at line " (to-string item/line)])
]

; ---------- status bar ----------
update-status: func [] [
    t: active-tab
    if none? t [
        statusbar/set-text sbar "No file" 0
        statusbar/set-text sbar "Ln 1, Col 1" 1
        statusbar/set-text sbar "" 2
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
    statusbar/set-text sbar (rejoin [name mark]) 0
    flag: "Saved"
    if t/modified [
        flag: "Modified"
    ]
    statusbar/set-text sbar flag 2
]

update-caret: func [line col] [
    if not none? sbar [
        statusbar/set-text sbar
            (rejoin ["Ln " (to-string line) ", Col " (to-string col)]) 1
    ]
]

on-notebook-change: func [nb index] [
    active-index: index
    update-status
    refresh-navigator
    t: active-tab
    if not none? t [
        cur: editor/get-cursor t/editor
        parts: cur/split ":"
        if (length? parts) = 2 [
            update-caret (to-integer (first parts)) (to-integer (second parts))
        ]
    ]
]

; ---------- menu actions (VID menus call zero-arg functions) ----------
menu-view-light: func [] [
    foreach t open-tabs [editor/set-theme t/editor "light"]
]
menu-view-dark: func [] [
    foreach t open-tabs [editor/set-theme t/editor "dark"]
]
menu-view-monokai: func [] [
    foreach t open-tabs [editor/set-theme t/editor "monokai"]
]
menu-view-qbasic: func [] [
    foreach t open-tabs [editor/set-theme t/editor "qbasic"]
]
menu-view-fold-all: func [] [
    t: active-tab
    if not none? t [editor/fold-all t/editor]
]
menu-view-unfold-all: func [] [
    t: active-tab
    if not none? t [editor/unfold-all t/editor]
]

menu-about: func [] [
    info "About"
        (rejoin [APP-NAME " " VERSION "^/^/A pro IDE for the reb dialect."
                 "^/UI declared with the VID dialect in one view [] block."
                 "^/Editor: Scintilla via reb_gui."])
]

; ---------- VID event adapters ----------
; VID event blocks run with no arguments; these adapters pull the
; current state (selected tab / row) from the faces themselves.
on-tab-change: func [] [
    idx: tabs/selected notebook
    on-notebook-change notebook idx
]

on-file-select-ev: func [] [
    idx: table/selected file-table
    on-file-select file-table idx
]

on-file-dclick-ev: func [] [
    idx: table/selected file-table
    on-file-double-click file-table idx
]

on-nav-activate-ev: func [] [
    idx: table/selected nav-table
    on-nav-activate nav-table idx
]

; ================================================================
; THE UI -- declared with the VID dialect
; ================================================================

starter: {
# reb IDE (VID edition)
# The main window is declared with the VID dialect:
#
#     view [ window ... splitter ... tabs ... ]
#
demo: func [x] [
    return x * 2
]
}

title-str: rejoin [APP-NAME "  " VERSION]

; keep the function nav pane at a quarter of the window width; the
; sash counts from the left of the editor pane, which is the window
; width minus the 240px file nav
fit-nav-pane: func [width] [
    if not none? inner-split [
        nav-w: to-integer (width / 4)
        splitter/position inner-split ((width - 240) - nav-w)
    ]
]

view [
    title title-str
    win: window 1280x820
    min-size 950x600
    center

    menu "&File" [
        item "&New^tCtrl+N" [on-new]
        item "&Open...^tCtrl+O" [on-open]
        recent-menu: submenu "Open &Recent" [
            item "(no recent files)" []
        ]
        separator
        item "&Save^tCtrl+S" [on-save]
        item "Save &As...^tCtrl+Shift+S" [on-save-as]
        separator
        item "&Close Tab^tCtrl+W" [on-close-tab]
        separator
        item "E&xit" [window/close win]
    ]
    menu "&Edit" [
        item "&Find / Replace...^tCtrl+F" [show-find-dialog]
    ]
    menu "&View" [
        item "Theme: &Light" [menu-view-light]
        item "Theme: &Dark" [menu-view-dark]
        item "Theme: &Monokai" [menu-view-monokai]
        item "Theme: &QBasic" [menu-view-qbasic]
        separator
        item "Fold &All" [menu-view-fold-all]
        item "&Unfold All" [menu-view-unfold-all]
        separator
        item "Refresh &Files^tF5" [on-refresh-explorer]
        item "Refresh F&unctions^tF6" [refresh-navigator]
    ]
    menu "&Run" [
        item "&Run Script^tF9" [on-run]
        item "Run &Silent (capture output)^tCtrl+F8" [on-run-silent]
        item "Run &JIT (compile + execute)^tCtrl+F9" [on-run-jit]
    ]
    menu "&Help" [
        item "&About" [menu-about]
    ]

    toolbar: panel [
        across 2
        button "New" [on-new] 56x26
        button "Open" [on-open] 56x26
        button "Save" [on-save] 56x26
        button "Save As" [on-save-as] 72x26
        button "Close Tab" [on-close-tab] 82x26
        button "Find/Replace" [show-find-dialog] 100x26
        button "Run" [on-run] 52x26
        button "Run Silent" [on-run-silent] 84x26
        button "Run JIT" [on-run-jit] 72x26
        button "Refresh" [on-refresh-editor] 68x26
    ]

    main-split: splitter "vertical" 240 [
        panel [
            across 2
            button "Back" [on-back] 46x26
            button "Fwd" [on-forward] 46x26
            button "Up" [on-up] 42x26
            button "Home" [on-home] 54x26
            button "Refresh" [on-refresh-explorer] 70x26
            below 4
            path-label: text here bold
            file-table: table ["Name"]
                on-select [on-file-select-ev]
                on-double-click [on-file-dclick-ev]
        ]
        panel [
            inner-split: splitter "vertical" 820 [
                panel [
                    notebook: tabs
                        on-change [on-tab-change]
                ]
                panel [
                    nav-hdr: text "FUNCTIONS" bold
                    nav-filter: field "" on-change [refresh-navigator]
                    nav-table: table ["Name" "Kind" "Line"] 220
                        on-double-click [on-nav-activate-ev]
                ]
            ]
        ]
    ]

    sbar: statusbar 3

    do [
        splitter/min-size main-split 160
        splitter/min-size inner-split 160
        table/column-width file-table 0 220
        ; function nav pane: a quarter of the window width, kept in
        ; step when the window is resized
        fit-nav-pane (pick window/get-size win 1)
        window/on-resize win (func [w wd ht] [fit-nav-pane wd])
        statusbar/set-text sbar "No file" 0
        statusbar/set-text sbar "Ln 1, Col 1" 1
        statusbar/set-text sbar "" 2

        bind win "KEY_SHORTCUT" "Ctrl+N" (func [e] [on-new])
        bind win "KEY_SHORTCUT" "Ctrl+O" (func [e] [on-open])
        bind win "KEY_SHORTCUT" "Ctrl+S" (func [e] [on-save])
        bind win "KEY_SHORTCUT" "Ctrl+Shift+S" (func [e] [on-save-as])
        bind win "KEY_SHORTCUT" "Ctrl+W" (func [e] [on-close-tab])
        bind win "KEY_SHORTCUT" "Ctrl+F" (func [e] [show-find-dialog])
        bind win "KEY_SHORTCUT" "F5" (func [e] [on-refresh-explorer])
        bind win "KEY_SHORTCUT" "F6" (func [e] [refresh-navigator])
        bind win "KEY_SHORTCUT" "F9" (func [e] [on-run])
        bind win "KEY_SHORTCUT" "Ctrl+F8" (func [e] [on-run-silent])
        bind win "KEY_SHORTCUT" "Ctrl+F9" (func [e] [on-run-jit])

        window/on-close win (func [w] [on-close-main w])

        load-recent
        rebuild-recent-menu
        do-refresh (to-string here)
        new-tab none starter
        refresh-navigator
        update-status
    ]
]
