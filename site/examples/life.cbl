       IDENTIFICATION DIVISION.
       PROGRAM-ID. LIFE.
      * Conway's Game of Life. The board is 16 rows of 48 bytes, and
      * what you see on the floor is the board itself, in memory.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 BOARD.
          05 BOARD-ROW            OCCURS 16.
             10 CELL              BINARY-CHAR UNSIGNED OCCURS 48.
       01 NEXT-BOARD.
          05 NEXT-ROW             OCCURS 16.
             10 NEXT-CELL         BINARY-CHAR UNSIGNED OCCURS 48.
       78 ALIVE                   VALUE 200.
       01 SEED                    PIC 9(9) COMP-5 VALUE 1959.
       01 R                       PIC S9(4) COMP-5.
       01 C                       PIC S9(4) COMP-5.
       01 OVER                      PIC S9(4) COMP-5.
       01 BELOW                   PIC S9(4) COMP-5.
       01 BEFORE-C                PIC S9(4) COMP-5.
       01 AFTER-C                 PIC S9(4) COMP-5.
       01 FRIENDS                 PIC S9(9) COMP-5.
       01 LIVING                  PIC S9(9) COMP-5.
       01 AGE                     PIC 9(4) VALUE 0.
       01 SHOWN                   PIC ZZ9.
       PROCEDURE DIVISION.
       MAIN-LINE.
           PERFORM VARYING R FROM 1 BY 1 UNTIL R > 16
               PERFORM VARYING C FROM 1 BY 1 UNTIL C > 48
                   COMPUTE SEED = FUNCTION MOD(SEED * 171 + 11, 30269)
                   MOVE 0 TO CELL(R, C)
                   IF FUNCTION MOD(SEED, 100) < 31
                       MOVE ALIVE TO CELL(R, C)
                   END-IF
               END-PERFORM
           END-PERFORM
           PERFORM ONE-GENERATION 200 TIMES
           STOP RUN.

       ONE-GENERATION.
           MOVE 0 TO LIVING
           PERFORM VARYING R FROM 1 BY 1 UNTIL R > 16
               COMPUTE OVER = R - 1
               IF OVER < 1 MOVE 16 TO OVER END-IF
               COMPUTE BELOW = R + 1
               IF BELOW > 16 MOVE 1 TO BELOW END-IF
               PERFORM ONE-CELL VARYING C FROM 1 BY 1 UNTIL C > 48
           END-PERFORM
           MOVE NEXT-BOARD TO BOARD
           ADD 1 TO AGE
           MOVE LIVING TO SHOWN
           DISPLAY "Generation " AGE ": " SHOWN " alive".

       ONE-CELL.
           COMPUTE BEFORE-C = C - 1
           IF BEFORE-C < 1 MOVE 48 TO BEFORE-C END-IF
           COMPUTE AFTER-C = C + 1
           IF AFTER-C > 48 MOVE 1 TO AFTER-C END-IF
           COMPUTE FRIENDS = CELL(OVER, BEFORE-C) + CELL(OVER, C)
                   + CELL(OVER, AFTER-C) + CELL(R, BEFORE-C)
                   + CELL(R, AFTER-C) + CELL(BELOW, BEFORE-C)
                   + CELL(BELOW, C) + CELL(BELOW, AFTER-C)
           DIVIDE ALIVE INTO FRIENDS
           MOVE 0 TO NEXT-CELL(R, C)
           IF FRIENDS = 3 OR (FRIENDS = 2 AND CELL(R, C) > 0)
               MOVE ALIVE TO NEXT-CELL(R, C)
               ADD 1 TO LIVING
           END-IF.
