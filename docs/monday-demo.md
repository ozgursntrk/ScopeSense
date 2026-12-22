# Monday demo, 3 minutes

One laptop, browser full screen (F11), voice on, signed in as **student**, home screen open.

| Time | Do | Say |
| --- | --- | --- |
| 0:00 | Home screen. Five traces are running. | "Last time you told us to do more with the topics of this course. So we rebuilt ScopeSense around one idea: a tutor that talks, draws and runs experiments." |
| 0:15 | Open **RC low-pass filter**, then **Try**, **Your hand**. Hand over the mouse. | "Professor, would you be the signal? Slowly first. Now shake it." |
| 0:45 | Let the number drop. | "Slow goes through. Fast doesn't. That is a low-pass filter, and nobody has seen a formula yet." |
| 0:55 | **Learn**, press play. Let two sentences run. | Say nothing. Let it teach. |
| 1:15 | Cut in: type or say "why is the output late?" | "You can interrupt it. It knows what is on the screen." |
| 1:30 | "Find the resistor for a cutoff of 500 hertz." | "It just ran a real circuit simulator eleven times. The language model never makes up a number." |
| 1:50 | Say "set the frequency to 100 hertz". Open **Check**, type 2, **Check it**. | "Two volts is the right answer. And it proves nothing, because the wrong wire also shows two volts." |
| 2:15 | **Play**, **Draw your guess**. Hand over the mouse, then **Show the real one**. | "The input is now three times faster. Professor, could you draw the output?" |
| 2:35 | Stop. | "Speech, language models with tools, PyTorch, hand tracking, Django, automatic tests. Which course topic would you like to see more of?" |

## If you have more time

**Find the fault.** In **Play**, measure the output, then the current, then accuse a part. If you skip the second measurement, the tutor may say "Right, but lucky." Say: "It checks if the evidence proves the answer."

**Beat the neural net.** One round against our PyTorch model.

### Your own lab photo

Open **Half-wave rectifier**. Say "set the input to 1 volt". In **Check**, **Use a photo**, pick the scope photo from your proposal. Enter 500 mV, 250 µs, yellow, then **Check this reading**. The tutor answers "That looks like the full input", which is the exact mistake from your proposal slide. In our test the photo gave 1.97 Vpp, and the scope itself printed 2.06. Say that the photo reading is about 5% off.

## If something fails

| Problem | Do this |
| --- | --- |
| No sound | Captions carry the lesson. Keep going. |
| Microphone or noisy room | Type. The same orders work. |
| No internet | Everything in this script still works. |
| Wrong answer from the tutor | Use the buttons under the sentence. |
| The app does not open at all | Play the backup video (93 seconds, with the tutor's voice). It is kept outside Git, in `tmp/monday`. |
| The app stops | Double-click **Start Bench.cmd** again. It takes a few seconds. |

## Likely questions

**Which numbers does the AI produce?** None. It picks a tool, ngspice computes, and a check rejects any sentence with a number that no tool returned.

**Does the camera or microphone send anything out?** The camera never does. A spoken question goes to Google only when Gemini is switched on. Otherwise it stays on this computer.

**Did you test it with students?** Say what is true on Monday. Do not claim learning results we have not measured.

**Is it finished?** Not yet: the phone app still uses the older screens, and so do exams.
