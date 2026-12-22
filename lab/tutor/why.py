"""Why each circuit behaves the way it does, in a few plain sentences. Used when no language model answers,
and given to the model as background when one does. Kept out of the lab records, so an exam never sends it."""

WHY = {
    # Experiment 1
    "Square wave with an offset": (
        "The wave jumps between 0 and 2 volts, so its middle sits at 1 volt. The DC part heats a resistor too, so the total RMS is more than the square wave alone.",
        "RMS adds as squares: 1 squared plus 1 squared, then the root."),
    "Diode across the output": (
        "Below about half a volt the diode is shut, and the output follows the input. Above that it opens and holds the output down, and R1 takes the rest.",
        "On the negative side the diode never opens, so that half comes through whole."),
    "Two diodes, back to back": (
        "One diode opens on the way up, the other on the way down. So the output can never get much further than one diode drop in either direction.",
        "On a square wave the RMS value is the same as the peak, so a cheap meter reads the diode voltage directly."),
    # Experiment 2
    "Bridge rectifier": (
        "Whichever side of the source is high, two diodes send it to the same end of the load. So both halves of the wave come out positive.",
        "The current always passes two diodes, so the peak is two drops lower than the input."),
    "Twice the capacitor": (
        "The two capacitors work as one with twice the size. It drains half as fast between two peaks, so the ripple gets smaller.",
        "The heavier the load, the faster it drains."),
    "Zener regulator": (
        "The zener takes whatever current the load doesn't need, so the output stays near its own voltage. When the load wants more than R1 can deliver, nothing is left for the zener and the output falls.",
        "At 330 ohms the load alone asks for about 14 milliamps."),
    # Experiment 3
    "Emitter-stabilized bias": (
        "RADJ and RB set the base current, and the transistor multiplies it. If the current grows, the voltage across RE grows too and pushes back.",
        "At 5 volts across the transistor, the output can move equally far both ways."),
    "Transistor as a switch": (
        "With no base current the transistor is shut and the output sits at the supply. Push enough current into the base and it opens fully, so the output drops to almost zero.",
        "In between it is an amplifier, and that range is narrow."),
    "Switching a square wave": (
        "High in, the transistor opens and pulls the output down. Low in, it shuts and RC pulls the output up. So the wave comes out upside down.",
        "At high frequencies the stored charge in the base has no time to leave, and the output can't keep up."),
    # Experiment 4
    "Loaded common-emitter stage": (
        "The input moves the emitter current a little. The same current flows through the bigger collector resistors, so the output moves more, and upside down.",
        "The gain is about the collector load divided by RE."),
    "Emitter capacitor added": (
        "For the signal, the capacitor is a short across RE. Now almost nothing holds the emitter current back, so the same input moves it much more.",
        "RE still sets the resting point, because the capacitor blocks DC."),
    "Emitter follower": (
        "The emitter follows the base, one diode drop lower, so the voltage hardly changes. But the current for the load comes from the supply, not from the source.",
        "If the load pulls more than the resting current on the way down, the transistor shuts and the wave is cut."),
    # Experiment 5
    "NMOS inverter transfer": (
        "Below the threshold no current flows and the output sits at the supply. Above it the current grows with the square of the gate voltage, and RD turns it into a falling output.",
        "Near the bottom the MOSFET acts like a small resistor."),
    "Drain current through RS": (
        "The gate has to be about 2 volts above the source before any current flows. After that, the voltage across RS shows the current directly.",
        "RS also pushes back: more current lifts the source and closes the gate a little."),
    "MOSFET amplifier": (
        "The gate voltage steers the drain current, and RD turns that current back into a bigger voltage, upside down. The gate itself takes no current.",
        "RS keeps the gain low but steady. A capacitor across it would raise the gain."),
    # Experiment 6
    "Bypassed amplifier design": (
        "In the middle of the band all three capacitors act like wires, and CE takes RE out of the way. For slow signals they stop doing that, one after the other, and the gain drops.",
        "CE usually decides the low end, because it sees the smallest resistance."),
    "Common-collector amplifier": (
        "The output copies the input, so the gain is about one, or zero decibels. It earns its place by driving heavy loads that the source could not.",
        "A smaller load moves the low end of the band up, because CO has less resistance to work with."),
    # Experiment 7
    "Current mirror": (
        "RREF sets a current through the left transistor. Both bases sit at the same voltage, so the right transistor carries the same current, whatever hangs on it.",
        "It only works while the right transistor has some voltage left. A big RL uses it all up."),
    "Differential pair with current mirror": (
        "The two transistors share one fixed current. If one side gets more, the other gets less, so only the difference between the inputs shows up at the output.",
        "Move both inputs together and nobody gains, so the output barely moves."),
    # Experiment 8
    "Comparator": (
        "Without feedback the op-amp only knows two answers. Is the input above the threshold, it goes to the plus supply. Is it below, it goes to the minus supply.",
        "The threshold comes from the divider of RI2 and RI3."),
    "Differentiator": (
        "The current through a capacitor shows how fast its voltage changes. RF turns that current into the output. A triangle has two slopes, so the output has two levels.",
        "RI limits the current when the input jumps."),
    # The basics, and labs from other courses
    "Resistive divider": (
        "The same current flows through both resistors, so each one takes its share of the voltage. The bigger resistor gets the bigger share.",
        "A load across R2 makes the lower part smaller, so the output drops."),
    "Diode limiter": (
        "Once the output reaches the diode voltage, the diode opens and lets the extra current through. So the top of the wave is cut off.",
        "The negative half never opens the diode."),
    "MOSFET switching and clipping": (
        "The gate swings through the threshold. Below it the MOSFET is shut and the output is high, above it the MOSFET opens and pulls the output down.",
        "The flat top and bottom are the two ends of its range."),
    "Long-tailed pair with degeneration": (
        "Both transistors share the current through RX. The input steers it from one side to the other. The emitter resistors make that steering gentler and more even.",
        "Bigger emitter resistors mean less gain and less distortion."),
    "Closed-loop gain and bandwidth": (
        "RF and RG feed about one percent of the output back, so the op-amp has to make the output a hundred times bigger to match its inputs. That uses up its speed, so high frequencies suffer first.",
        "Gain times bandwidth stays about the same."),
    "Active low-pass synthesis": (
        "R1 and C1 hold back fast signals. The op-amp then makes what is left ten times bigger, and it keeps the load away from the filter.",
        "The filter sets the cutoff, the two feedback resistors set the gain."),
    "Miller capacitance and bandwidth": (
        "One end of CM moves up while the other moves down, forty times further. So the source has to charge it as if it were forty times bigger.",
        "That is why a tiny capacitor from collector to base limits an amplifier."),
    "BJT bias under supply ripple": (
        "Noise on the supply reaches the collector through RC almost in full, because the transistor holds its current steady.",
        "A capacitor from the supply to ground is the usual cure."),
}  # fmt: skip


def spoken_lines():
    return {f"why-{n}": short for n, (short, _) in enumerate(WHY.values())}
