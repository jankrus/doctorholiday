# docs/presentation

Presentation of 15 minutes with the examiner (brief §6) and the live demo (#53).

- [slides.md](slides.md): the slides (11, in German), the source. [slides.pptx](slides.pptx) is the editable export with speaker notes, [slides.pdf](slides.pdf) the handout; `make slides` rebuilds both.
- [demo-script.md](demo-script.md): time plan with speakers, checklist before the exam, the six demo steps with commands, expected output and a fallback for each, likely questions with answers, a table for the backup recordings and one for the timed rehearsals.

Not done yet and needs the team: the backup recordings and the two timed rehearsals (sections 5 and 6 of the demo script).

`reference.pptx` is pandoc's default PowerPoint template with smaller text (title 28 pt, body 16 pt instead of 33 and 24 pt), used only for `slides.pptx`. With the default sizes the slides with five two-line bullets overflow the slide. To recreate it: `docker run --rm <pandoc image> --print-default-data-file reference.pptx > default.pptx`, then lower the sizes of `titleStyle` and `bodyStyle` in `ppt/slideMasters/slideMaster1.xml` and of the Two Content layout (`slideLayout4.xml`).
