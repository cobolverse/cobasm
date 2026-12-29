       IDENTIFICATION DIVISION.
       PROGRAM-ID. GUESS.
      * It is thinking of a number. The number is in memory, of
      * course: click on SECRET if you would rather cheat.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 SECRET                  PIC 9(3) VALUE 0.
       01 ANSWER                  PIC X(10).
       01 NUMBER-SAID             PIC 9(9) COMP-5.
       01 TRIES                   PIC 9(2) VALUE 0.
       01 NOW-IS                  PIC 9(8).
       01 DONE                    PIC X VALUE "N".
       PROCEDURE DIVISION.
       MAIN-LINE.
           ACCEPT NOW-IS FROM TIME
           COMPUTE SECRET = FUNCTION MOD(NOW-IS + 87, 100) + 1
           DISPLAY "I have a number from 1 to 100. Guess it."
           PERFORM ONE-GUESS UNTIL DONE = "Y"
           STOP RUN.

       ONE-GUESS.
           MOVE SPACES TO ANSWER
           ACCEPT ANSWER
           IF ANSWER = SPACES
               DISPLAY "It was " SECRET "."
               MOVE "Y" TO DONE
           ELSE
               ADD 1 TO TRIES
               COMPUTE NUMBER-SAID = FUNCTION NUMVAL(ANSWER)
               EVALUATE TRUE
                   WHEN NUMBER-SAID < SECRET
                       DISPLAY "Higher."
                   WHEN NUMBER-SAID > SECRET
                       DISPLAY "Lower."
                   WHEN OTHER
                       DISPLAY "Yes! That took you " TRIES "."
                       MOVE "Y" TO DONE
               END-EVALUATE
           END-IF.
