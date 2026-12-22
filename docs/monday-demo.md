# Monday demo, 5 minutes

One laptop, browser full screen (F11), voice on, signed in as **student**, home screen open. Both of you stand at the laptop. Press the yellow button once before you start, so the browser asks for the microphone early. Keep a second browser window signed in as **instructor**.

| Time | Do | Say |
| --- | --- | --- |
| 0:00 | Home screen. Scroll once to the bottom and back. | "This is our lab assistant. All eight EE315 experiments are in it, 33 circuits. You asked us to do more with the topics of this course, so now an AI tutor sits under every page." |
| 0:20 | **Experiment 2, Zener regulator, Measure**. Type 4.65, then 0.19. | "I type what I measured. The first one is right. The second one is wrong, and it tells me why: I measured half of the swing. That is the mistake from our proposal." |
| 0:45 | Click the logo. Point at **Study with me**. Click **Fix it**. | "It remembers. My mistake is now the first thing to study." |
| 0:55 | Type 0.38. Then **Next step**, and let the lesson play for two steps. | Say nothing. The circuit moves while the tutor talks. |
| 1:20 | Click **Predict** in the line of steps. Draw your guess, roughly. **Show the real one**. | "I have to commit before I see the answer. The solid line is ngspice, not the language model." |
| 1:50 | **Next step**. Press the yellow button and answer out loud: "The load takes all the current that R1 can deliver." | "It listens for ideas, not for exact words. One is still missing." |
| 2:10 | Add: "So no current is left for the zener." Then **Next step**, and answer the last question. | "The last one is without help. The question can come from Gemini, but Gemini can only pick changes that ngspice has already run." |
| 2:40 | Open **Experiment 5, NMOS inverter, Try, Your hand, Use my camera**. Move slowly. | "Now my hand is the gate voltage. Low, and the transistor sleeps. High, and it pulls the output down." |
| 3:10 | Say "open the RC filter", then **Scope**, then "measure the delay". | "It operates the scope like we do, and reads the number off the cursors." |
| 3:45 | Instructor window. **Build an exam**. Type "four circuits, rectifiers and one amplifier". Change one value. **Give this exam**. | "One sentence makes an exam. Every circuit has new part values, and ngspice computes the new answers." |
| 4:20 | Student window, reload. Open the new exam, type any number, ask "what should it be?". | "Same lab, exam mode. It saves the number and gives nothing away. The server holds the answers back, not the page." |
| 4:40 | Stop. | "Speech, agents with tools, a circuit simulator, PyTorch, hand tracking, Django, automatic tests. Which part would you like to see grow?" |

The questions in **Study** may be different on Monday, because Gemini writes them for the record of this student. Read them before you answer. Without internet you get ours: the load goes down to 100 ohms, and the last answer is 8.85 milliamps.

Before you start, open the Zener regulator once as **student** and check that row 2 of **Measure** is not already right.

Practice the hand part in the room where you present, with its light. If the hand does not follow well there, use the mouse. It is the same feature, and nobody misses the camera.

After practice, remove your exam with **Delete** on the instructor page. That works while no student has saved a number in it.

## If you have more time

**The lab viva for two.** Open the **RC low-pass filter, Measure**, type 2, then 1.69. Then **Report, Lab viva for two**. It asks each of you about your own numbers and hands a missing idea to the partner. If the microphone hears a word wrong, touch the text box: the timer stops and you can fix it.

**Cut in.** Say "teach me how a diode works" on the home screen. While it talks, ask "why?".

**Mess it up, I'll fix it.** In **Scope**. It breaks the settings, and you repair them.

**The ripple.** Open **Experiment 2, Bridge with a 22 µF capacitor** and say "measure the ripple". It zooms in, loses the trace, and explains why AC coupling brings it back.

**Draw your guess** and **Find the fault.** In **Play**, on the five bench circuits. If you skip the second measurement, the tutor may say "Right, but lucky." Say: "It checks if the evidence proves the answer."

### Your own lab photo

Open **Experiment 1, Half-wave rectifier**. In **Measure**, **Use a photo**, pick the scope photo from your proposal. Enter 500 mV, 250 µs, yellow. Look at the rows it filled in and check one. In our test the photo gave 1.97 Vpp, and the scope itself printed 2.06. Say that the photo reading is about 5% off.

## If something fails

| Problem | Do this |
| --- | --- |
| No sound | Captions carry the lesson. Keep going. |
| Microphone or noisy room | Type. The same orders work, and every spoken answer can be typed. |
| No internet | Everything in this script still works. Study uses our own questions then. |
| Wrong answer from the tutor | Use the buttons under the sentence. |
| The app does not open at all | Play the backup video. It is kept outside Git, in `tmp/monday`. |
| The app stops | Double-click **Start ScopeSense.cmd** again. It takes a few seconds. |

## Likely questions

**Which numbers does the AI produce?** None. It picks a tool, ngspice computes, and a check leaves out any sentence with a number that nobody measured.

**Who writes the study questions?** We wrote a lesson and three questions for every circuit, and tests run their numbers through ngspice. With internet, Gemini writes three questions for this student from the student's own record. If one of them fails a check, ours takes its place.

**How good is the tutor?** We ask it the same 60 questions after each change. It got 34 right before the last rewrite and AFTER_SCORE after it. We wrote the questions and decided what counts as right ourselves, so this measures progress, not learning.

**Does the camera or microphone send anything out?** The camera never does. A spoken question goes to Google only when Gemini is switched on. Otherwise it stays on this computer.

**Is Study or the viva a grade?** No. Both are practice, and they say so.

**Is that a real oscilloscope?** No. The screen and the knobs are ours, the waves come from ngspice. The commands follow the Rigol manual, but nothing is connected.

**Did you test it with students?** Say what is true on Monday. Do not claim learning results we have not measured.

**Where do the labs come from?** We wrote the netlists of the eight manuals by hand and checked them with ngspice. The PDF reader from the first version is still in the code, but no longer on the screen, because the course already has its circuits.

**Is it finished?** Not yet: the phone app still uses the older screens. All 33 practice circuits have a lesson and a study session. Five of them also have games and the viva for two.
