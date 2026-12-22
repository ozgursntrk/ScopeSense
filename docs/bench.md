# The bench

How the app at `/` works. The first screen lists every lab: **Exam** on top, **Practice** below. A circuit has the pages of a real lab, **Prelab, Try, Scope, Measure, Report**, and one tutor under all of them. The instructor signs in at the same address. The workshop at `/classic/` imports and edits labs.

## Run it

Double-click **Start ScopeSense.cmd** (port 8471, the database in `%LOCALAPPDATA%\ScopeSense`). The window lists what is switched on. Everything works with no model and no network; a model makes the tutor better at open questions.

| Optional | How |
| --- | --- |
| Gemini | `ENABLE_GEMINI=1` and `GEMINI_API_KEY` in `.env`. `GEMINI_DAILY_LIMIT` (200) caps calls per day. `GEMINI_TUTOR_MODEL` is a list of models. When the first one is over its free quota, the next one answers. |
| Local Qwen | Starts by itself if Ollama is in the ScopeSense folder. `TUTOR_LOCAL_MODEL=0` turns it off. |
| Natural voice for new sentences | **Install natural voice.cmd**, about 100 MB once. |
| Azure Speech | `ENABLE_AZURE=1` with a key and region. Off by default. |

**Test the tutor.cmd** asks the models 30 student sentences and 12 viva answers, and counts what they got right.

## Every circuit is alive

`lab/manuals.py` holds the eight EE315 experiments, written by hand from the manuals: netlist, readings, questions, and what each load or part change does. `python manage.py manuals` adds them to a database, and leaves them alone when they are already there. ngspice computes every expected value.

`course.py` turns any published lab into a circuit you can use: sliders for its parts, the wave of every node, the practice scope, and an explanation of what a part does. This includes labs that an instructor imported from a PDF. Circuits from the manuals are drawn by hand in `drawings.js`. Any other netlist gets the automatic drawing.

Five circuits also have **Learn** and **Play**: a narrated lesson, your own hand or voice as the signal, the games, and the spoken exam. These are the RC low-pass filter, half-wave rectifier, bridge with a capacitor, voltage-divider bias and op-amp integrator.

## Checking a reading

The student types a number. The server compares it with ngspice, stores it, and answers right, close or wrong. For a wrong one, `evidence.meaning` asks what else in this circuit has that value: half of the swing, the input, the drop across the transistor, a factor of ten from the probe, a wrong prefix, a wrong sign. The sentence names the likely cause and what to do next. It does not give the expected value.

In an exam the server saves the number and says nothing. `policy.py` decides what may leave the server, and `lab/test_course.py` checks that no expected value, wave or explanation does.

## How the tutor works

```
question -> rules.command     clear orders run at once, no model needed
         -> agent loop        a brain picks a tool, the server runs it, up to 4 steps
              brains.py       Gemini, then Qwen, behind one Brain interface
              tools.py        change_part, find_value, scope_measure, scope_set, check_reading ...
              number check    every number must come from ngspice, a setting or the question
         -> rules.topic       built-in answers if no brain is available (words.py has the general ones)
```

A model never supplies a number. A sentence with an unsupported number is sent back once or twice, then replaced by a built-in answer. The screen shows which tools ran and who answered.

`circuits.py` runs ngspice for every setting. `evidence.py` decides what a reading proves: a value that fits the target **and** a usual mix-up is "undecided", and the app suggests the next measurement that separates them.

## The practice oscilloscope

`scope.py` holds the settings of a two channel scope and what they do to the picture. `scope.js` draws the panel and the screen. The waves are the ngspice waves of the circuit as it is set right now.

**The tutor operates it.** Each measurement is a list of moves: turn this control to that value, and say why. The number at the end is read off the cursors, at the resolution of the setting that the tutor chose. A test compares every reading with ngspice. On the ripple, the tutor first zooms in the way everybody tries, loses the trace, and then switches to AC coupling.

**The student operates it.** Every knob works with the mouse, the wheel, the keyboard and by voice ("half a volt per division on channel 1").

**Mess it up, I'll fix it.** Three rounds with one or two wrong settings. `scope.look` lists what is wrong with a picture, so the app knows when it is repaired, without comparing it with one right answer. The faults are the ones people really make: scale, time base, position, trigger level, coupling, and a probe menu that does not match the probe.

**Show the commands** prints the same move as a real scope would receive it. The syntax is SCPI from the Rigol DS1000Z programming guide. Nothing is sent anywhere.

In the bridge lab channel 1 stays empty on purpose. The source floats there, and a second ground clip would short a diode.

## The lab viva

`viva.py` builds four questions from what the two partners measured. If their first reading came from the wrong wire, that becomes one of the questions. One partner answers. An idea that is still missing goes to the other one, with a nudge that does not give it away. In the prediction question the tutor changes the circuit after both had their say, and ngspice settles it.

A language model listens for ideas if one is available. Otherwise word patterns do, and a test makes sure that every model answer contains its own ideas. A quote on the final card is always a copy of the student's words: if a model returns a quote that nobody said, the server takes the matching part of the real answer. The viva gives no grade and saves nothing on the server.

After the first press on the yellow button, the microphone opens by itself after each question and closes after about two seconds of silence. The tutor knows who is speaking because it asked that person. It does not recognize voices.

## The two paper games

**Draw your guess** (`guess.py`). The student draws the output, then ngspice's trace appears on top. The server names the main difference: size, timing, level, or upside down.

**Find the fault** (`faults.py`). One part of the circuit is changed in the netlist. The student gets two measurements and accuses a part. The answer separates a proof from a lucky guess, by asking which other suspects would have given the same two measurements. A test checks that every case can be solved with two.

## What is simulated, and what is not

| On screen | Comes from |
| --- | --- |
| Generator traces, readouts, checks | ngspice, for exactly the values shown |
| Your hand, RC | The same RC equation, solved in the browser, time slowed 1000 times |
| Your hand, bridge and integrator | The same circuit equations, solved in the browser, slowed 100 and 1000 times. The diode drop comes from ngspice. |
| Your hand, diode and transistor | A lookup in an ngspice sweep of the same circuit. No capacitances. |
| A voice | The same first-order filter or the same ngspice curve, on real audio. The RC level is honest. The transistor output is scaled down to fit a loudspeaker. |
| Moving dots | Direction and relative size of the simulated current. Not electron speed. |
| Use a photo | The trace found in the photo, scaled by the two settings the student confirms. About 5% off on the one real lab photo we checked. |
| Draw your guess, Find the fault | ngspice, for healthy and broken netlists. In the transistor drawing game the wiggle is read off an ngspice sweep. |
| Practice scope | ngspice waves, with a little drawn noise. In the transistor lab a 0.4 Vpp, 1 kHz wiggle on the base is read off an ngspice sweep. AC coupling subtracts the mean. |
| Op-amp integrator | The reviewed lab model: no supply limits, no slew rate. The sliders stop before a real op-amp on 15 V would clip. |
| Beat the neural net | `faults.pt`, a small PyTorch network trained on synthetic waves |

Hand tracking is MediaPipe Hands 0.4 (Apache 2.0), run in the browser. No picture leaves the computer. The recorded voices are Kokoro (Apache 2.0). Fonts are Bricolage Grotesque and Shantell Sans (OFL).

## Tests

```
python manage.py test lab.test_tutor lab.test_course
node tools/test_bench.js --shots shots
```

After editing a spoken line in `lab/tutor`, record the changed lines with `tools/make_voice.py`. A test fails while a recording is missing or out of date.
