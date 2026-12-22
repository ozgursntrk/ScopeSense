# Monday demo, 5 minutes

One laptop, browser full screen (F11), voice on, signed in as **student**, home screen open. Both of you stand at the laptop. Press the yellow button once before you start, so the browser asks for the microphone early. Keep a second browser window signed in as **instructor**.

| Time | Do | Say |
| --- | --- | --- |
| 0:00 | Home screen. Scroll once to the bottom and back. | "This is our lab assistant. All eight EE315 experiments are in it, for practice and for the exam. Last time you told us to do more with the topics of this course, so an AI tutor now sits under every page." |
| 0:20 | **Experiment 2, Zener regulator, Prelab**. Type 0.036. Open one hint. Type 15m. | "You start with the questions, like in a real lab." |
| 0:45 | **Measure**. Type 4.65, then 0.19. | "I type what I measured. The first one is right. The second one is wrong, and it tells me why: I measured half of the swing. That is the mistake from our proposal." |
| 1:15 | Type or say "double RL", then "why?". | "It runs a new simulation and explains it. The numbers come from ngspice, never from the language model." |
| 1:40 | Back, **RC low-pass filter, Scope**. "Set it up for me." Let it finish. | Say nothing. It explains each knob while it turns it. |
| 2:10 | "Measure the delay." Press **Show the commands**. | "It reads the number off the cursors, like we do. And these are the commands a real Rigol scope would get." |
| 2:35 | **Measure**. Type 2, then 1.69. Then **Report, Lab viva for two**. | "We measured the wrong wire first. Watch what it does with that." |
| 2:50 | First question. Partner A gives half an answer: "the capacitor needs time to charge". Partner B adds: "the input turns around before it is full". | "It passed the missing half to my partner." |
| 3:20 | Next question: it asks about the wrong first number. Answer it. Then **Finish here**. | "This card shows who explained what, in our own words. A report written by an AI can't do that." |
| 3:45 | Home, **Mock exam, Measure**. Type any number. Ask "what should it be?". | "Same lab, exam mode. It saves the number and gives nothing away. The server holds the answers back, not the page." |
| 4:10 | Instructor window. **See the class**, then point at **Give as exam** and **Release the results**. | "The instructor sees what the class got wrong, and turns any lab into an exam." |
| 4:30 | Stop. | "Speech, agents with tools, a circuit simulator, PyTorch, hand tracking, Django, automatic tests. Which part would you like to see grow?" |

Practice the two viva answers out loud, with your real voices, at least three times. If the microphone hears a word wrong, touch the text box: the timer stops and you can fix it.

Type a number in the mock exam only on the day itself, or use up to three attempts for each reading. To start clean, let the instructor press **Back to practice** and then **Give as exam** again.

## If you have more time

**Teach me.** On the home screen say "teach me how a diode works". It opens the lab and starts the lesson. Cut in with "why?".

**Mess it up, I'll fix it.** In **Scope**. It breaks the settings, and you repair them.

**The ripple.** Open **Experiment 2, Bridge with a 22 µF capacitor** and say "measure the ripple". It zooms in, loses the trace, and explains why AC coupling brings it back.

**You are the signal.** In **Try**, **Your hand**. Slow goes through, fast doesn't.

**Draw your guess** and **Find the fault.** In **Play**. If you skip the second measurement, the tutor may say "Right, but lucky." Say: "It checks if the evidence proves the answer."

**A PDF becomes a lab.** Instructor, **Import a lab from PDF**. Have the import finished before you start.

### Your own lab photo

Open **Experiment 1, Half-wave rectifier**. In **Measure**, **Use a photo**, pick the scope photo from your proposal. Enter 500 mV, 250 µs, yellow. Look at the rows it filled in and check one. In our test the photo gave 1.97 Vpp, and the scope itself printed 2.06. Say that the photo reading is about 5% off.

## If something fails

| Problem | Do this |
| --- | --- |
| No sound | Captions carry the lesson. Keep going. |
| Microphone or noisy room | Type. The same orders work, and the viva takes typed answers too. |
| No internet | Everything in this script still works. |
| Wrong answer from the tutor | Use the buttons under the sentence. |
| The app does not open at all | Play the backup video (2 minutes 40, with the tutor's voice). It is kept outside Git, in `tmp/monday`. |
| The app stops | Double-click **Start ScopeSense.cmd** again. It takes a few seconds. |

## Likely questions

**Which numbers does the AI produce?** None. It picks a tool, ngspice computes, and a check rejects any sentence with a number that no tool returned.

**Does the camera or microphone send anything out?** The camera never does. A spoken question goes to Google only when Gemini is switched on. Otherwise it stays on this computer.

**Is the viva a grade?** No. It is practice, and it says so. It listens for ideas and shows the student's own words, so a teacher can judge the judge.

**Does it know our voices?** No. It knows who is speaking because it asked that person by name. Telling voices apart is a possible next step.

**Is that a real oscilloscope?** No. The screen and the knobs are ours, the waves come from ngspice. The commands follow the Rigol manual, but nothing is connected.

**Did you test it with students?** Say what is true on Monday. Do not claim learning results we have not measured.

**Where do the labs come from?** We wrote the netlists of the eight manuals by hand and checked them with ngspice. A new PDF can be imported, and an instructor reviews it before students see it.

**Is it finished?** Not yet: the phone app still uses the older screens. Five of the 33 practice circuits have a narrated lesson and games. The others have the tutor, the scope and everything else.
