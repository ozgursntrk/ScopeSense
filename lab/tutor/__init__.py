"""The talking tutor: circuits, lessons, an agent that uses tools, and three check activities.

circuits.py   what each lab is, and how to run it in ngspice
lessons.py    narrated lesson scripts and spoken-exam questions
evidence.py   decides what a student's reading can and cannot prove
tools.py      the actions the tutor may take
brains.py     Gemini, local Qwen and the built-in rules, behind one interface
agent.py      the loop that lets a brain use tools, and checks its numbers
speech.py     speech in and speech out
api.py        the HTTP layer, Practice only
"""
