       IDENTIFICATION DIVISION.
       PROGRAM-ID. BYTE.
      *----------------------------------------------------------------
      * The pixel program of a block: solder mask with the byte printed
      * on it, two hexadecimal digits, or a letter where the byte is
      * text. What was just run glows gold, what was written coral and
      * what was read mint, and fades. The letters come from one sheet,
      * where every dot says how near it is to the edge of the ink, so
      * they are sharp from close by, and from far away they dissolve
      * into the colour of their block.
      *----------------------------------------------------------------
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 HEAT-POWER               COMP-1 VALUE 2.4.
          88 HEAT-POWER-RANGE      VALUE 0 THRU 8.
       01 PRINT-POWER              COMP-1 VALUE 0.85.
          88 PRINT-POWER-RANGE     VALUE 0 THRU 3.
       LOCAL-STORAGE SECTION.
       01 INK-NO                   PIC S9(9) COMP-5.
       01 BYTE-NO                  PIC S9(9) COMP-5.
       01 GLYPH-NO                 PIC S9(9) COMP-5.
       01 HIGH-DIGIT               PIC S9(9) COMP-5.
       01 S-ROW                    PIC S9(9) COMP-5.
       01 S-COL                    PIC S9(9) COMP-5.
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
       01 G-X                      COMP-1.
       01 G-Y                      COMP-1.
       01 K-X                      COMP-1.
       01 K-Y                      COMP-1.
       01 N-1                      COMP-1.
       01 N-2                      COMP-1.
       01 NEAR-INK                 COMP-1.
       01 SHARP                    COMP-1.
       01 PRINTED                  COMP-1.
       01 EDGE                     COMP-1.
       01 LIGHT                    COMP-1.
       01 THIN                     COMP-1.
       LINKAGE SECTION.
       COPY BLOCK.
      * 128 letters, 16 to a row, each 32 dots wide and 40 high.
       01 LETTERS.
          05 LETTER-ROW OCCURS 320 TIMES.
             10 LETTER-DOT OCCURS 512 TIMES.
                15 LETTER-NEAR     COMP-1.
       01 COLOR-OUT.
          05 OUT-R                 COMP-1.
          05 OUT-G                 COMP-1.
          05 OUT-B                 COMP-1.
       PROCEDURE DIVISION USING ON-FACE HANDED-FACTS HANDED-MORE
                                COLOR-OUT.
       MAIN-LINE.
           COMPUTE INK-NO = HM-INK + 0.5
           COMPUTE BYTE-NO = HF-VALUE * 255 + 0.5
           PERFORM CHOOSE-THE-INK
           PERFORM FIND-THE-HEAT
           COMPUTE BODY-R = 0.006 + INK-R * 0.045
           COMPUTE BODY-G = 0.016 + INK-G * 0.045
           COMPUTE BODY-B = 0.013 + INK-B * 0.045
      *    on the floor, a high byte is a bright one
           IF INK-NO >= 10
               COMPUTE N-1 = HF-VALUE * HF-VALUE * 0.30
               COMPUTE BODY-R = BODY-R + INK-R * N-1
               COMPUTE BODY-G = BODY-G + INK-G * N-1
               COMPUTE BODY-B = BODY-B + INK-B * N-1
           END-IF
           MOVE HM-LIGHT TO LIGHT
           IF FACE-NO < 0.5
               PERFORM PAINT-THE-FRONT
           ELSE
               PERFORM PAINT-A-SIDE
           END-IF
      *    far away, a little of it is lost in the dark
           COMPUTE THIN = FUNCTION EXP(0 - FUNCTION MAX(0, HM-FAR - 40)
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
           COMPUTE HOT = FUNCTION MAX(HF-WROTE, HF-READ)
           IF INK-NO < 8
               MOVE 1.00 TO HOT-R
               MOVE 0.56 TO HOT-G
               MOVE 0.12 TO HOT-B
           ELSE
               IF HF-WROTE >= HF-READ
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
           IF HM-DOTS < 14
               IF INK-NO = 10 AND BYTE-NO > 32 AND BYTE-NO < 127
                   PERFORM PRINT-A-LETTER
               ELSE
                   IF BYTE-NO > 0 OR INK-NO < 10
                       PERFORM PRINT-TWO-DIGITS
                   END-IF
               END-IF
               COMPUTE SHARP = FUNCTION MIN(1, (14 - HM-DOTS) / 7)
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
           IF HF-MARK > 0.5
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

      * Two digits, side by side in the middle of the front.
       PRINT-TWO-DIGITS.
           COMPUTE U = (ON-A + 1) * 0.5
           COMPUTE V = (1 - ON-B) * 0.5
           COMPUTE HIGH-DIGIT = BYTE-NO / 16
           IF U < 0.5
               MOVE HIGH-DIGIT TO GLYPH-NO
               COMPUTE G-X = (U - 0.10) / 0.40
           ELSE
               COMPUTE GLYPH-NO = BYTE-NO - HIGH-DIGIT * 16
               COMPUTE G-X = (U - 0.50) / 0.40
           END-IF
      *    where 0 to 9 and A to F are among the letters
           IF GLYPH-NO < 10
               COMPUTE GLYPH-NO = GLYPH-NO + 48
           ELSE
               COMPUTE GLYPH-NO = GLYPH-NO + 55
           END-IF
           COMPUTE G-Y = (V - 0.14) / 0.72
           PERFORM READ-THE-SHEET.

       PRINT-A-LETTER.
           COMPUTE U = (ON-A + 1) * 0.5
           COMPUTE V = (1 - ON-B) * 0.5
           MOVE BYTE-NO TO GLYPH-NO
           COMPUTE G-X = (U - 0.12) / 0.76
           COMPUTE G-Y = (V - 0.02) / 0.96
           PERFORM READ-THE-SHEET.

      * G-X and G-Y are 0 to 1 on a letter. The four nearest dots are
      * blended, and PRINTED is how much of this pixel is ink.
       READ-THE-SHEET.
           IF G-X > 0 AND G-X < 1 AND G-Y > 0 AND G-Y < 1
               COMPUTE K-X = G-X * 30.98 + 0.01
               COMPUTE K-Y = G-Y * 38.98 + 0.01
               COMPUTE S-COL = K-X
               COMPUTE S-ROW = K-Y
               COMPUTE K-X = K-X - S-COL
               COMPUTE K-Y = K-Y - S-ROW
               COMPUTE HIGH-DIGIT = GLYPH-NO / 16
               COMPUTE S-ROW = S-ROW + HIGH-DIGIT * 40 + 1
               COMPUTE S-COL = S-COL + (GLYPH-NO - HIGH-DIGIT * 16)
                             * 32 + 1
               COMPUTE N-1 = LETTER-NEAR(S-ROW, S-COL) * (1 - K-X)
                           + LETTER-NEAR(S-ROW, S-COL + 1) * K-X
               COMPUTE N-2 = LETTER-NEAR(S-ROW + 1, S-COL)
                           * (1 - K-X)
                           + LETTER-NEAR(S-ROW + 1, S-COL + 1) * K-X
               COMPUTE NEAR-INK = N-1 * (1 - K-Y) + N-2 * K-Y
      *        the sheet's edge is eight dots soft
               COMPUTE SHARP = 0.02 + HM-DOTS * 0.11
               COMPUTE PRINTED = FUNCTION MAX(0, FUNCTION MIN(1,
                       (NEAR-INK - 0.5) / SHARP + 0.5))
           END-IF.
