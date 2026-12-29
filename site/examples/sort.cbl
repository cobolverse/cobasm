       IDENTIFICATION DIVISION.
       PROGRAM-ID. SORTING.
      * Sixty-four bytes, out of order, and an insertion sort.
      * Watch the bytes of TOWERS on the board.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 TOWERS.
          05 TOWER                BINARY-CHAR UNSIGNED OCCURS 64.
       01 SEED                    PIC 9(9) COMP-5 VALUE 88.
       01 I                       PIC 9(4) COMP-5.
       01 J                       PIC 9(4) COMP-5.
       01 HELD                    PIC 9(4) COMP-5.
       01 MOVES                   PIC 9(6) VALUE 0.
       PROCEDURE DIVISION.
       MAIN-LINE.
           PERFORM VARYING I FROM 1 BY 1 UNTIL I > 64
               COMPUTE SEED = FUNCTION MOD(SEED * 137 + 41, 65521)
               COMPUTE TOWER(I) = FUNCTION MOD(SEED, 251) + 5
           END-PERFORM
           PERFORM VARYING I FROM 2 BY 1 UNTIL I > 64
               MOVE TOWER(I) TO HELD
               MOVE I TO J
               PERFORM SLIDE-ONE UNTIL J < 2 OR TOWER(J - 1) <= HELD
               MOVE HELD TO TOWER(J)
           END-PERFORM
           DISPLAY "Sorted, with " MOVES " moves."
           DISPLAY "Lowest  " TOWER(1)
           DISPLAY "Highest " TOWER(64)
           STOP RUN.

       SLIDE-ONE.
           MOVE TOWER(J - 1) TO TOWER(J)
           SUBTRACT 1 FROM J
           ADD 1 TO MOVES.
