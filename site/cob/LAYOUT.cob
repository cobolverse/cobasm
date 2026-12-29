       IDENTIFICATION DIVISION.
       PROGRAM-ID. LAYOUT.
      *----------------------------------------------------------------
      * Where every byte stands. It runs once for each program, on the
      * CPU. A byte is a block: the code is a curved wall, read from
      * the top left, with a small gap after each instruction and none
      * broken over two rows. In front of it stand the registers, four
      * by four, and to the right the stack, with its highest address
      * on top. WORKING-STORAGE lies on the floor, a district for each
      * item. The blocks shrink until everything fits.
      *
      * PLACES has them in this order: registers, stack, the cells of
      * the districts, code.
      *----------------------------------------------------------------
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       78 WALL-RADIUS              VALUE 44.
       78 WALL-MIDDLE-Z            VALUE 14.
       78 WALL-LONG                VALUE 76.
       78 WALL-TALL                VALUE 17.
       78 WALL-FOOT                VALUE 9.
       78 FLOOR-WIDE               VALUE 46.
       78 FLOOR-DEEP               VALUE 17.
       78 FLOOR-BACK               VALUE -3.
       78 WORD-GAP                 VALUE 0.36.
       01 N                        PIC S9(9) COMP-5.
       01 K                        PIC S9(9) COMP-5.
       01 J                        PIC S9(9) COMP-5.
       01 D                        PIC S9(9) COMP-5.
       01 ROW-NO                   PIC S9(9) COMP-5.
       01 COL-NO                   PIC S9(9) COMP-5.
       01 WIDE                     PIC S9(9) COMP-5.
       01 DEEP                     PIC S9(9) COMP-5.
       01 TRIES                    PIC S9(9) COMP-5.
       01 S                        COMP-2.
       01 ALONG                    COMP-2.
       01 HEIGHT                   COMP-2.
       01 TURN                     COMP-2.
       01 AT-X                     COMP-2.
       01 AT-Z                     COMP-2.
       01 SHELF                    COMP-2.
       01 LONG-ROW                 COMP-2.
       01 FITS                     PIC S9(4) COMP-5.
       LINKAGE SECTION.
       01 JOB.
          05 INS-COUNT             PIC S9(9) COMP-5.
          05 CODE-FIRST            PIC S9(9) COMP-5.
          05 STACK-WORDS           PIC S9(9) COMP-5.
          05 DISTRICT-COUNT        PIC S9(9) COMP-5.
          05 CODE-SIZE             COMP-2.
          05 DATA-SIZE             COMP-2.
          05 WALL-TOP              COMP-2.
          05 TOTAL                 PIC S9(9) COMP-5.
       01 INS-TABLE.
          05 INS-LONG              PIC S9(9) COMP-5 OCCURS 24576.
       01 DISTRICTS.
          05 DISTRICT OCCURS 256 TIMES.
             10 D-CELLS            PIC S9(9) COMP-5.
             10 D-FIRST            PIC S9(9) COMP-5.
             10 D-X                COMP-2.
             10 D-Z                COMP-2.
             10 D-WIDE             COMP-2.
             10 D-DEEP             COMP-2.
             10 D-ASKED            PIC S9(9) COMP-5.
       01 PLACES.
          05 PLACE OCCURS 28672 TIMES.
             10 P-X                COMP-2.
             10 P-Y                COMP-2.
             10 P-Z                COMP-2.
             10 P-SIZE             COMP-2.
             10 P-SIN              COMP-2.
             10 P-COS              COMP-2.
             10 P-LIES             COMP-2.
             10 P-SPARE            COMP-2.
       PROCEDURE DIVISION USING JOB INS-TABLE DISTRICTS PLACES.
       MAIN-LINE.
           MOVE 0 TO N
           PERFORM RACK-THE-REGISTERS
           PERFORM STACK-THE-STACK
           PERFORM LAY-THE-DISTRICTS
           MOVE N TO CODE-FIRST
           PERFORM BUILD-THE-WALL
           MOVE N TO TOTAL
           GOBACK.

      * Register K is in row K / 4, column K mod 4, and its highest
      * byte is on the left, as a number is written.
       RACK-THE-REGISTERS.
           PERFORM VARYING K FROM 0 BY 1 UNTIL K > 15
               COMPUTE ROW-NO = FUNCTION INTEGER(K / 4)
               COMPUTE COL-NO = K - ROW-NO * 4
               PERFORM VARYING J FROM 0 BY 1 UNTIL J > 7
                   ADD 1 TO N
                   COMPUTE P-X(N) = (COL-NO - 1.5) * 9.6
                                  + 3.5 * 0.92 - J * 0.92
                   COMPUTE P-Y(N) = 7.5 - ROW-NO * 1.9
                   MOVE -10 TO P-Z(N)
                   MOVE 0.92 TO P-SIZE(N)
                   MOVE 0 TO P-SIN(N) P-LIES(N)
                   MOVE 1 TO P-COS(N)
               END-PERFORM
           END-PERFORM.

      * Word 0 is the highest. The stack faces the middle.
       STACK-THE-STACK.
           PERFORM VARYING K FROM 0 BY 1 UNTIL K >= STACK-WORDS
               PERFORM VARYING J FROM 0 BY 1 UNTIL J > 7
                   ADD 1 TO N
                   COMPUTE ALONG = (3.5 - J) * 0.7
                   MOVE -0.58 TO P-SIN(N)
                   MOVE 0.8146 TO P-COS(N)
                   COMPUTE P-X(N) = 27 + ALONG * 0.8146
                   COMPUTE P-Z(N) = -6 + ALONG * 0.58
                   COMPUTE P-Y(N) = 0.5 + (STACK-WORDS - 1 - K) * 0.72
                   MOVE 0.7 TO P-SIZE(N)
                   MOVE 0 TO P-LIES(N)
               END-PERFORM
           END-PERFORM.

      * Shelves of districts from the front, smaller until they fit.
       LAY-THE-DISTRICTS.
           MOVE 1.15 TO S
           MOVE 0 TO FITS
           PERFORM VARYING TRIES FROM 1 BY 1
                   UNTIL FITS = 1 OR TRIES > 60
               PERFORM TRY-THE-SHELVES
               IF FITS = 0
                   COMPUTE S = S * 0.93
               END-IF
           END-PERFORM
           MOVE S TO DATA-SIZE
           PERFORM VARYING D FROM 1 BY 1 UNTIL D > DISTRICT-COUNT
               MOVE N TO D-FIRST(D)
               COMPUTE WIDE = D-WIDE(D) / S + 0.5
               PERFORM VARYING K FROM 0 BY 1 UNTIL K >= D-CELLS(D)
                   ADD 1 TO N
                   COMPUTE ROW-NO = FUNCTION INTEGER(K / WIDE)
                   COMPUTE COL-NO = K - ROW-NO * WIDE
                   COMPUTE P-X(N) = D-X(D) + (COL-NO + 0.5) * S
                   MOVE 0 TO P-Y(N)
                   COMPUTE P-Z(N) = D-Z(D) + (ROW-NO + 0.5) * S
                   MOVE S TO P-SIZE(N)
                   MOVE 0 TO P-SIN(N)
                   MOVE 1 TO P-COS(N) P-LIES(N)
               END-PERFORM
           END-PERFORM.

       TRY-THE-SHELVES.
           MOVE 1 TO FITS
           COMPUTE AT-X = FLOOR-WIDE / -2
           MOVE FLOOR-BACK TO AT-Z
           MOVE 0 TO SHELF
           MOVE 1 TO J
           PERFORM VARYING D FROM 1 BY 1 UNTIL D > DISTRICT-COUNT
               PERFORM SHAPE-A-DISTRICT
               IF AT-X + WIDE * S > FLOOR-WIDE / 2
                   PERFORM CENTRE-THE-SHELF
                   COMPUTE AT-X = FLOOR-WIDE / -2
                   COMPUTE AT-Z = AT-Z + SHELF + 1.1
                   MOVE 0 TO SHELF
                   MOVE D TO J
               END-IF
               MOVE AT-X TO D-X(D)
               MOVE AT-Z TO D-Z(D)
               COMPUTE D-WIDE(D) = WIDE * S
               COMPUTE D-DEEP(D) = DEEP * S
               COMPUTE AT-X = AT-X + WIDE * S + 0.9
               IF DEEP * S > SHELF
                   COMPUTE SHELF = DEEP * S
               END-IF
           END-PERFORM
           MOVE DISTRICT-COUNT TO D
           ADD 1 TO D
           PERFORM CENTRE-THE-SHELF
           IF AT-Z + SHELF > FLOOR-BACK + FLOOR-DEEP
               MOVE 0 TO FITS
           END-IF.

      * The districts from J up to D stand in the middle.
       CENTRE-THE-SHELF.
           COMPUTE ALONG = (FLOOR-WIDE / 2 - AT-X + 0.9) / 2
           PERFORM VARYING K FROM J BY 1 UNTIL K >= D
               COMPUTE D-X(K) = D-X(K) + ALONG
           END-PERFORM.

      * A short item is one row, a long one about three by one, unless
      * the page asked for a width, such as a row of a table.
       SHAPE-A-DISTRICT.
           IF D-CELLS(D) <= 12
               MOVE D-CELLS(D) TO WIDE
           ELSE
               COMPUTE WIDE = FUNCTION SQRT(D-CELLS(D) * 3) + 0.99
               IF D-ASKED(D) > 0
                   MOVE D-ASKED(D) TO WIDE
               END-IF
      *        a row the page asked for is worth smaller blocks
               IF WIDE > FLOOR-WIDE / S
                   IF WIDE <= 80
                       MOVE 0 TO FITS
                   ELSE
                       COMPUTE WIDE = FLOOR-WIDE / S - 1
                   END-IF
               END-IF
           END-IF
           COMPUTE DEEP = FUNCTION INTEGER((D-CELLS(D) + WIDE - 1)
                        / WIDE).

       BUILD-THE-WALL.
           MOVE 1.2 TO S
           MOVE 0 TO FITS
           PERFORM VARYING TRIES FROM 1 BY 1
                   UNTIL FITS = 1 OR TRIES > 90
               PERFORM COUNT-THE-ROWS
               IF ROW-NO * S * 1.08 <= WALL-TALL
                   MOVE 1 TO FITS
               ELSE
                   COMPUTE S = S * 0.96
               END-IF
           END-PERFORM
           MOVE S TO CODE-SIZE
           COMPUTE WALL-TOP = WALL-FOOT + ROW-NO * S * 1.08
      *    a short program isn't as wide as the wall can be
           COMPUTE LONG-ROW = LONG-ROW * S
           MOVE 0 TO ALONG
           MOVE 1 TO ROW-NO
           PERFORM VARYING K FROM 1 BY 1 UNTIL K > INS-COUNT
               IF ALONG + INS-LONG(K) > WALL-LONG / S
                   MOVE 0 TO ALONG
                   ADD 1 TO ROW-NO
               END-IF
               COMPUTE HEIGHT = WALL-TOP - (ROW-NO - 0.5) * S * 1.08
               PERFORM VARYING J FROM 1 BY 1 UNTIL J > INS-LONG(K)
                   ADD 1 TO N
                   COMPUTE TURN = ((ALONG + 0.5) * S - LONG-ROW / 2)
                                / WALL-RADIUS
                   COMPUTE P-SIN(N) = 0 - FUNCTION SIN(TURN)
                   COMPUTE P-COS(N) = FUNCTION COS(TURN)
                   COMPUTE P-X(N) = 0 - P-SIN(N) * WALL-RADIUS
                   COMPUTE P-Z(N) = WALL-MIDDLE-Z
                                  - P-COS(N) * WALL-RADIUS
                   MOVE HEIGHT TO P-Y(N)
                   MOVE S TO P-SIZE(N)
                   MOVE 0 TO P-LIES(N)
                   ADD 1 TO ALONG
               END-PERFORM
               ADD WORD-GAP TO ALONG
           END-PERFORM.

       COUNT-THE-ROWS.
           MOVE 1 TO ROW-NO
           MOVE 0 TO ALONG LONG-ROW
           PERFORM VARYING K FROM 1 BY 1 UNTIL K > INS-COUNT
               IF ALONG + INS-LONG(K) > WALL-LONG / S
                   MOVE 0 TO ALONG
                   ADD 1 TO ROW-NO
               END-IF
               COMPUTE ALONG = ALONG + INS-LONG(K)
               IF ALONG > LONG-ROW
                   MOVE ALONG TO LONG-ROW
               END-IF
               ADD WORD-GAP TO ALONG
           END-PERFORM.
