Rebol [
    Title: "Python interop from reb"
]

; real Python modules are used through paths; blocks pass as data
np: import "numpy"
data: [1 2 3 4 5]
print join "mean: " np/mean data
print join "std:  " np/std data

; callbacks and dialect blocks see the same bindings
make-line: func [values] [
    total: 0
    foreach v values [ total: total + v ]
    return total
]
print join "sum:  " make-line data

; pandas works the same way; the dict native builds real Python dicts
pd: import "pandas"
frame: pd/DataFrame (dict [a [1 2 3] b [4 5 6]])
print frame/describe
