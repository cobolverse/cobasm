       IDENTIFICATION DIVISION.
       PROGRAM-ID. BOARD.
      *----------------------------------------------------------------
      * What is behind the blocks: a perforated circuit board from here
      * to the dark, with a copper ring round every hole and a trace
      * here and there, and above it nothing. For each pixel, the way
      * the eye looks through it is followed down to the board.
      *----------------------------------------------------------------
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 COPPER-LIGHT             COMP-1 VALUE 0.04.
          88 COPPER-LIGHT-RANGE    VALUE 0 THRU 1.
       01 PITCH                    COMP-1 VALUE 2.
       LOCAL-STORAGE SECTION.
       01 U                        COMP-1.
       01 V                        COMP-1.
       01 WAY-X                    COMP-1.
       01 WAY-Y                    COMP-1.
       01 WAY-Z                    COMP-1.
       01 AHEAD-BY                 COMP-1.
       01 AT-X                     COMP-1.
       01 AT-Z                     COMP-1.
       01 CELL-X                   COMP-1.
       01 CELL-Z                   COMP-1.
       01 H-X                      COMP-1.
       01 H-Z                      COMP-1.
       01 OUT-FAR                  COMP-1.
       01 SOFT                     COMP-1.
       01 RING                     COMP-1.
       01 HOLE                     COMP-1.
       01 TRACE-1                  COMP-1.
       01 LUCK                     COMP-1.
       01 LIT                      COMP-1.
       01 GLOW                     COMP-1.
       LINKAGE SECTION.
       COPY LOOK.
       COPY LIGHTS.
      * How much is happening, from 0 to 1.
       01 BUSY                     COMP-1.
       01 FRAME.
          05 SCREEN-W              COMP-1.
          05 SCREEN-H              COMP-1.
       01 PIXEL.
          05 PIXEL-X               COMP-1.
          05 PIXEL-Y               COMP-1.
       01 COLOR-OUT.
          05 OUT-R                 COMP-1.
          05 OUT-G                 COMP-1.
          05 OUT-B                 COMP-1.
       PROCEDURE DIVISION USING LOOK FRAME PIXEL COLOR-OUT.
       MAIN-LINE.
           COMPUTE U = (PIXEL-X / SCREEN-W - 0.5) * VIEW-SPREAD
                     * VIEW-ASPECT
           COMPUTE V = (PIXEL-Y / SCREEN-H - 0.5) * VIEW-SPREAD
           COMPUTE WAY-X = AHEAD-X + SIDE-X * U + OVER-X * V
           COMPUTE WAY-Y = AHEAD-Y + SIDE-Y * U + OVER-Y * V
           COMPUTE WAY-Z = AHEAD-Z + SIDE-Z * U + OVER-Z * V
      *    above the board: dark, with a haze behind the wall
           COMPUTE GLOW = FUNCTION EXP(0 - FUNCTION ABS(WAY-Y) * 5)
           COMPUTE OUT-R = 0.0016 + GLOW * 0.0040
           COMPUTE OUT-G = 0.0036 + GLOW * 0.0110
           COMPUTE OUT-B = 0.0032 + GLOW * 0.0090
           IF WAY-Y < -0.0005
               COMPUTE AHEAD-BY = (-0.05 - EYE-Y) / WAY-Y
               IF AHEAD-BY > 0
                   PERFORM PAINT-THE-BOARD
               END-IF
           END-IF
           GOBACK.

       PAINT-THE-BOARD.
           COMPUTE AT-X = EYE-X + WAY-X * AHEAD-BY
           COMPUTE AT-Z = EYE-Z + WAY-Z * AHEAD-BY
           COMPUTE OUT-FAR = FUNCTION SQRT(AT-X * AT-X + (AT-Z + 4)
                           * (AT-Z + 4))
           COMPUTE CELL-X = FUNCTION INTEGER(AT-X / PITCH)
           COMPUTE CELL-Z = FUNCTION INTEGER(AT-Z / PITCH)
           COMPUTE H-X = AT-X / PITCH - CELL-X - 0.5
           COMPUTE H-Z = AT-Z / PITCH - CELL-Z - 0.5
      *    a pixel's size here, on the board, in holes
           COMPUTE SOFT = AHEAD-BY * VIEW-SPREAD / SCREEN-H / PITCH
                        * (1 + 0.5 / (0.08 + FUNCTION ABS(WAY-Y)))
           COMPUTE SOFT = FUNCTION MAX(0.012, SOFT)
           COMPUTE LIT = FUNCTION EXP(0 - OUT-FAR * OUT-FAR * 0.0009)
           COMPUTE RING = FUNCTION SQRT(H-X * H-X + H-Z * H-Z)
           COMPUTE HOLE = FUNCTION MAX(0, FUNCTION MIN(1,
                          (0.13 - RING) / SOFT + 0.5))
           COMPUTE RING = FUNCTION MAX(0, FUNCTION MIN(1,
                          (0.075 - FUNCTION ABS(RING - 0.19)) / SOFT
                          + 0.5))
      *    some rows and columns have a trace from hole to hole
           COMPUTE LUCK = FUNCTION SIN(CELL-Z * 12.99 + FUNCTION
                          INTEGER(CELL-X / 7) * 78.23) * 4375.85
           COMPUTE LUCK = LUCK - FUNCTION INTEGER(LUCK)
           MOVE 0 TO TRACE-1
           IF LUCK > 0.72
               COMPUTE TRACE-1 = FUNCTION MAX(0, FUNCTION MIN(1,
                       (0.07 - FUNCTION ABS(H-Z)) / SOFT + 0.5))
           END-IF
           COMPUTE LUCK = FUNCTION SIN(CELL-X * 39.35 + FUNCTION
                          INTEGER(CELL-Z / 5) * 11.14) * 4375.85
           COMPUTE LUCK = LUCK - FUNCTION INTEGER(LUCK)
           IF LUCK > 0.80
               COMPUTE TRACE-1 = FUNCTION MAX(TRACE-1, FUNCTION MIN(1,
                       (0.07 - FUNCTION ABS(H-X)) / SOFT + 0.5))
           END-IF
      *    too far to see a hole: its average
           COMPUTE GLOW = FUNCTION MAX(0, FUNCTION MIN(1,
                          (SOFT - 0.12) * 5))
           COMPUTE RING = RING + (0.16 - RING) * GLOW
           COMPUTE HOLE = HOLE * (1 - GLOW)
           COMPUTE TRACE-1 = TRACE-1 * (1 - GLOW)
           COMPUTE RING = FUNCTION MAX(RING, TRACE-1 * 0.42)
                        * COPPER-LIGHT * (1 + BUSY * 0.5)
           COMPUTE OUT-R = OUT-R + LIT * (0.0022 + RING * 1.0)
           COMPUTE OUT-G = OUT-G + LIT * (0.0105 + RING * 0.56)
           COMPUTE OUT-B = OUT-B + LIT * (0.0070 + RING * 0.22)
           COMPUTE HOLE = 1 - HOLE * 0.85
           COMPUTE OUT-R = OUT-R * HOLE
           COMPUTE OUT-G = OUT-G * HOLE
           COMPUTE OUT-B = OUT-B * HOLE.
