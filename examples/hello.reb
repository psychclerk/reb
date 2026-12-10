Rebol [
    Title: "Hello reb"
]

print "Hello from the reb dialect!"

name: "World"

greet: func [who [string!]] [
    return join "Hello, " who
]

print greet name

; blocks are data until you do them
cmds: [print "deferred block"]
do cmds

; infix operators, parens for grouping
print (2 + 3) * 4

; control flow
foreach word [alpha beta gamma] [
    print join "item: " word
]

count: 0
while [count < 3] [
    count: count + 1
]
print join "count is " count

; python interop: real modules, used through paths
math: import "math"
print math/sqrt 16
