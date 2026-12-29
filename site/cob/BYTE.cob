       IDENTIFICATION DIVISION.
       PROGRAM-ID. BYTE.
      *----------------------------------------------------------------
      * The pixel program of a block: solder mask with the byte printed
      * on it, two hexadecimal digits, or a letter where the byte is
      * text. What was just run glows gold, what was written coral and
      * what was read mint, and fades. The letters are cob3d's sheet,
      * printed by READ-THE-LETTER, so they are sharp from close by,
      * and from far away they dissolve into the colour of their block.
      * A block that is clear is thin glass with a bright edge.
      *----------------------------------------------------------------
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 HEAT-POWER               COMP-1 VALUE 2.4.
          88 HEAT-POWER-RANGE      VALUE 0 THRU 8.
       01 PRINT-POWER              COMP-1 VALUE 0.85.
          88 PRINT-POWER-RANGE     VALUE 0 THRU 3.
      * A front is this far from its middle to its edge.
       78 HALF-FACE                VALUE 0.46.
       LOCAL-STORAGE SECTION.
       COPY PRINTWS.
      * On the front, A and B run from -1 to 1 across it and up it.
       01 ON-A                     COMP-1.
       01 ON-B                     COMP-1.
       01 HIGH-UP                  COMP-1.
       01 FAR-OFF                  COMP-1.
       01 INK-NO                   PIC S9(9) COMP-5.
       01 BYTE-NO                  PIC S9(9) COMP-5.
       01 GLYPH-NO                 PIC S9(9) COMP-5.
       01 HIGH-DIGIT               PIC S9(9) COMP-5.
       01 INK-R                    COMP-1.
       01 INK-G                    COMP-1.
       01 INK-B                    COMP-1.
       01 BODY-R                   COMP-1.
       01 BODY-G                   COMP-1.
       01 BODY-B                   COMP-1.
       01 HOT-R                    COMP-1.
       01 HOT-G                    COMP-1.
       01 HOT-B                    COMP-1.
       01 HOT                      COMP-1.
       01 U                        COMP-1.
       01 V                        COMP-1.
       01 N-1                      COMP-1.
       01 N-2                      COMP-1.
       01 SHARP                    COMP-1.
       01 PRINTED                  COMP-1.
       01 EDGE                     COMP-1.
       01 LIGHT                    COMP-1.
       01 THIN                     COMP-1.
       LINKAGE SECTION.
       COPY SURFACE.
       COPY HANDED.
       COPY LETTERS.
       COPY LIGHTS.
       01 VIEW-SPREAD              COMP-1.
       01 FRAME.
          05 SCREEN-W              COMP-1.
          05 SCREEN-H              COMP-1.
       01 COLOR-OUT.
          05 OUT-R                 COMP-1.
          05 OUT-G                 COMP-1.
          05 OUT-B                 COMP-1.
          05 OUT-A                 COMP-1.
      * TINT is the byte, how lately it was written or run, and read;
      * its ink is TINT-OWN, its mark KIT-FLASH, and
      * its size KIT-GLOW.
       PROCEDURE DIVISION USING SPOT FACING KIT TINT ON-SHAPE
                                SHAPE-FACING CORNERS-OFF COLOR-OUT.
       MAIN-LINE.
           COMPUTE INK-NO = TINT-OWN + 0.5
           COMPUTE BYTE-NO = TINT-R * 255 + 0.5
           COMPUTE ON-A = ON-X / HALF-FACE
           COMPUTE ON-B = ON-Y / HALF-FACE
           MOVE ON-Z TO HIGH-UP
           COMPUTE FAR-OFF = FUNCTION SQRT((EYE-X - SPOT-X) ** 2
                   + (EYE-Y - SPOT-Y) ** 2 + (EYE-Z - SPOT-Z) ** 2)
           PERFORM CHOOSE-THE-INK
           PERFORM FIND-THE-HEAT
           COMPUTE BODY-R = 0.006 + INK-R * 0.045
           COMPUTE BODY-G = 0.016 + INK-G * 0.045
           COMPUTE BODY-B = 0.013 + INK-B * 0.045
      *    on the floor, a high byte is a bright one
           IF INK-NO >= 10
               COMPUTE N-1 = TINT-R * TINT-R * 0.30
               COMPUTE BODY-R = BODY-R + INK-R * N-1
               COMPUTE BODY-G = BODY-G + INK-G * N-1
               COMPUTE BODY-B = BODY-B + INK-B * N-1
           END-IF
      *    One lamp, up and to the left.
           MOVE 1 TO OUT-A
           IF KIT-PAINT < 1.5
               COMPUTE LIGHT = 0.72 + FACING-Y * 0.18 - FACING-X * 0.2
               IF SF-CLEAR > 0.02
                   PERFORM PAINT-THE-GLASS
               ELSE
                   PERFORM PAINT-THE-FRONT
               END-IF
           ELSE
               COMPUTE LIGHT = 0.42 - FACING-X * 0.16 + FACING-Y * 0.24
                             - FACING-Z * 0.05
               PERFORM PAINT-A-SIDE
               IF SF-CLEAR > 0.02
                   COMPUTE OUT-A = (1 - SF-CLEAR) * 0.25
               END-IF
           END-IF
      *    far away, a little of it is lost in the dark
           COMPUTE THIN = FUNCTION EXP(0 - FUNCTION MAX(0, FAR-OFF - 40)
                        * 0.006)
           COMPUTE OUT-R = OUT-R * THIN
           COMPUTE OUT-G = OUT-G * THIN
           COMPUTE OUT-B = OUT-B * THIN
           GOBACK.

      * 1 to 7 are the parts of an instruction, in their order.
       CHOOSE-THE-INK.
           EVALUATE INK-NO
      *        prefixes and REX
               WHEN 1 MOVE 0.62 TO INK-R MOVE 0.46 TO INK-G
                      MOVE 0.95 TO INK-B
      *        the opcode
               WHEN 2 MOVE 1.00 TO INK-R MOVE 0.72 TO INK-G
                      MOVE 0.30 TO INK-B
      *        ModRM and SIB
               WHEN 3 MOVE 0.35 TO INK-R MOVE 0.85 TO INK-G
                      MOVE 0.62 TO INK-B
               WHEN 4 MOVE 0.55 TO INK-R MOVE 0.88 TO INK-G
                      MOVE 0.36 TO INK-B
      *        the displacement and the immediate
               WHEN 5 MOVE 0.34 TO INK-R MOVE 0.62 TO INK-G
                      MOVE 0.95 TO INK-B
               WHEN 6 MOVE 0.95 TO INK-R MOVE 0.45 TO INK-G
                      MOVE 0.42 TO INK-B
      *        registers, the stack
               WHEN 8 MOVE 0.95 TO INK-R MOVE 0.80 TO INK-G
                      MOVE 0.52 TO INK-B
               WHEN 9 MOVE 0.72 TO INK-R MOVE 0.78 TO INK-G
                      MOVE 0.70 TO INK-B
      *        text, numbers in digits, numbers in binary, constants
               WHEN 10 MOVE 0.62 TO INK-R MOVE 0.95 TO INK-G
                      MOVE 0.72 TO INK-B
               WHEN 11 MOVE 0.98 TO INK-R MOVE 0.80 TO INK-G
                      MOVE 0.40 TO INK-B
               WHEN 12 MOVE 0.45 TO INK-R MOVE 0.75 TO INK-G
                      MOVE 1.00 TO INK-B
               WHEN OTHER MOVE 0.60 TO INK-R MOVE 0.62 TO INK-G
                      MOVE 0.66 TO INK-B
           END-EVALUATE.

      * Gold for code, coral for a write, mint for a read.
       FIND-THE-HEAT.
           COMPUTE HOT = FUNCTION MAX(TINT-G, TINT-B)
           IF INK-NO < 8
               MOVE 1.00 TO HOT-R
               MOVE 0.56 TO HOT-G
               MOVE 0.12 TO HOT-B
           ELSE
               IF TINT-G >= TINT-B
                   MOVE 1.00 TO HOT-R
                   MOVE 0.24 TO HOT-G
                   MOVE 0.13 TO HOT-B
               ELSE
                   MOVE 0.16 TO HOT-R
                   MOVE 0.95 TO HOT-G
                   MOVE 0.66 TO HOT-B
               END-IF
           END-IF.

       PAINT-THE-FRONT.
           MOVE 0 TO PRINTED
      *    dots of a letter to a pixel: a front is 64 of them high
           COMPUTE LETTER-DOTS = FAR-OFF * VIEW-SPREAD / SCREEN-H
                               * CELL-HIGH / KIT-GLOW
           IF LETTER-DOTS < 22
               IF INK-NO = 10 AND BYTE-NO > 32 AND BYTE-NO < 127
                   PERFORM PRINT-A-LETTER
               ELSE
                   IF BYTE-NO > 0 OR INK-NO < 10
                       PERFORM PRINT-TWO-DIGITS
                   END-IF
               END-IF
               COMPUTE SHARP = FUNCTION MIN(1,
                       (22 - LETTER-DOTS) / 11)
           ELSE
               MOVE 0 TO SHARP
           END-IF
      *    where the digits are too small, their average
           COMPUTE THIN = 0.16
           IF BYTE-NO = 0
               MOVE 0.05 TO THIN
           END-IF
           COMPUTE PRINTED = PRINTED * SHARP + THIN * (1 - SHARP)
           COMPUTE EDGE = FUNCTION MAX(FUNCTION ABS(ON-A),
                          FUNCTION ABS(ON-B))
           COMPUTE EDGE = FUNCTION MAX(0, (EDGE - 0.90) * 10)
           COMPUTE LIGHT = LIGHT * (1 + EDGE * 0.7)
           IF INK-NO < 8
               COMPUTE N-1 = PRINT-POWER * 0.5
           ELSE
               COMPUTE N-1 = PRINT-POWER
           END-IF
           COMPUTE OUT-R = BODY-R * LIGHT + INK-R * PRINTED * N-1
           COMPUTE OUT-G = BODY-G * LIGHT + INK-G * PRINTED * N-1
           COMPUTE OUT-B = BODY-B * LIGHT + INK-B * PRINTED * N-1
      *    hot: the face is lit, and the print is dark on it
           COMPUTE N-2 = HOT * HOT * HEAT-POWER * (1 - PRINTED * SHARP
                       * 0.94)
           COMPUTE OUT-R = OUT-R * (1 - HOT) + HOT-R * N-2
                         + HOT-R * HOT * 0.12
           COMPUTE OUT-G = OUT-G * (1 - HOT) + HOT-G * N-2
                         + HOT-G * HOT * 0.12
           COMPUTE OUT-B = OUT-B * (1 - HOT) + HOT-B * N-2
                         + HOT-B * HOT * 0.12
           IF KIT-FLASH > 0.5
               COMPUTE EDGE = FUNCTION MAX(FUNCTION ABS(ON-A),
                              FUNCTION ABS(ON-B))
               IF EDGE > 0.80
                   MOVE 1.5 TO OUT-R
                   MOVE 1.7 TO OUT-G
                   MOVE 1.6 TO OUT-B
               ELSE
                   COMPUTE OUT-R = OUT-R + 0.05
                   COMPUTE OUT-G = OUT-G + 0.07
                   COMPUTE OUT-B = OUT-B + 0.06
               END-IF
           END-IF.

      * A side is darker toward its foot.
       PAINT-A-SIDE.
           COMPUTE LIGHT = LIGHT * (0.35 + HIGH-UP * 0.65)
           COMPUTE N-2 = HOT * HOT * HEAT-POWER * (0.10 + HIGH-UP
                       * HIGH-UP * 0.7)
           COMPUTE OUT-R = BODY-R * LIGHT * 1.6 + HOT-R * N-2
           COMPUTE OUT-G = BODY-G * LIGHT * 1.6 + HOT-G * N-2
           COMPUTE OUT-B = BODY-B * LIGHT * 1.6 + HOT-B * N-2.

      * Glass: hardly there, but for its edge and what just happened.
       PAINT-THE-GLASS.
           COMPUTE EDGE = FUNCTION MAX(FUNCTION ABS(ON-A),
                          FUNCTION ABS(ON-B))
           COMPUTE EDGE = FUNCTION MAX(0, (EDGE - 0.84) * 6)
           COMPUTE N-1 = 0.05 + EDGE * 0.35
           COMPUTE OUT-R = INK-R * N-1 + HOT-R * HOT * 0.8
           COMPUTE OUT-G = INK-G * N-1 + HOT-G * HOT * 0.8
           COMPUTE OUT-B = INK-B * N-1 + HOT-B * HOT * 0.8
           COMPUTE OUT-A = FUNCTION MIN(1, (1 - SF-CLEAR)
                         * (0.5 + EDGE * 3 + HOT * 4)).

      * Two digits, side by side in the middle of the front.
       PRINT-TWO-DIGITS.
           COMPUTE U = (ON-A + 1) * 0.5
           COMPUTE V = (1 - ON-B) * 0.5
           COMPUTE HIGH-DIGIT = BYTE-NO / 16
           IF U < 0.5
               MOVE HIGH-DIGIT TO GLYPH-NO
               COMPUTE LETTER-ACROSS = (U - 0.30) / 0.68 + 0.5
           ELSE
               COMPUTE GLYPH-NO = BYTE-NO - HIGH-DIGIT * 16
               COMPUTE LETTER-ACROSS = (U - 0.70) / 0.68 + 0.5
           END-IF
      *    where 0 to 9 and A to F are among the letters
           IF GLYPH-NO < 10
               COMPUTE LETTER-CELL = GLYPH-NO + 48
           ELSE
               COMPUTE LETTER-CELL = GLYPH-NO + 55
           END-IF
           COMPUTE LETTER-DOWN = (V - 0.5) / 1.02 + 0.5
           PERFORM READ-THE-LETTER
           MOVE LETTER-INK TO PRINTED.

       PRINT-A-LETTER.
           MOVE BYTE-NO TO LETTER-CELL
           COMPUTE LETTER-ACROSS = ON-A * 0.42 + 0.5
           COMPUTE LETTER-DOWN = 0.5 - ON-B * 0.42
           PERFORM READ-THE-LETTER
           MOVE LETTER-INK TO PRINTED.

       COPY LETTERING.
