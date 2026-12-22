# Monday demo, 4 minutes

One laptop, browser full screen (F11), voice on, signed in as **student**, home screen open. Both of you stand at the laptop. Press the yellow button once before you start, so the browser asks for the microphone early.

| Time | Do | Say |
| --- | --- | --- |
| 0:00 | Home screen. Five traces are running. | "Last time you told us to do more with the topics of this course. So we built one thing properly: a lab tutor that talks, runs experiments, uses the instruments, and then asks us questions." |
| 0:15 | Open **RC low-pass filter**, press play in **Learn**. Let two sentences run, then cut in: "why is the output late?" | "You can interrupt it. It knows what is on the screen." |
| 0:45 | **Scope**. | "This is how a scope looks when you switch it on. Most students lose their first ten minutes here." |
| 0:55 | Say or type "set it up for me". Let it finish. | Say nothing. It explains each knob while it turns it. |
| 1:25 | "Measure the delay." Press **Show the commands**. | "It reads the number off the cursors, like we do. And these are the commands a real Rigol scope would get for the same moves." |
| 1:50 | **Mess it up, I'll fix it**. One of you repairs round one. | "Now it broke the settings, and we have to repair them." |
| 2:15 | **Check**. Type 2, then 1.69. Then **Lab viva for two**. | "We measured the wrong wire first. Watch what it does with that." |
| 2:30 | First question. Partner A gives half an answer: "the capacitor needs time to charge". Partner B adds: "the input turns around before it is full". | "It passed the missing half to my partner." |
| 3:00 | Next question: it asks about the wrong first number. Answer it. Then **Finish here**. | "This card shows who explained what, in our own words. A report written by an AI can't do that." |
| 3:30 | Stop. | "Speech, agents with tools, a circuit simulator, PyTorch, hand tracking, Django, automatic tests. Which part would you like to see grow?" |

Practice the two viva answers out loud, with your real voices, at least three times. If the microphone hears a word wrong, touch the text box: the timer stops and you can fix it.

## If you have more time

**The ripple.** Open **Bridge with a reservoir** and say "measure the ripple". It zooms in, loses the trace, and explains why AC coupling brings it back.

**You are the signal.** In **Try**, **Your hand**. Slow goes through, fast doesn't.

**Draw your guess.** In **Play**. You draw the output, then the real one appears on top.

**Find the fault.** In **Play**, measure the output, then the current, then accuse a part. If you skip the second measurement, the tutor may say "Right, but lucky." Say: "It checks if the evidence proves the answer."

**Beat the neural net.** One round against our PyTorch model.

### Your own lab photo

Open **Half-wave rectifier**. Say "set the input to 1 volt". In **Check**, **Use a photo**, pick the scope photo from your proposal. Enter 500 mV, 250 µs, yellow, then **Check this reading**. The tutor answers "That looks like the full input", which is the exact mistake from your proposal slide. In our test the photo gave 1.97 Vpp, and the scope itself printed 2.06. Say that the photo reading is about 5% off.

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

**Is it finished?** Not yet: the phone app still uses the older screens, and so do exams.
