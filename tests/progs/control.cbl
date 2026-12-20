      * PERFORM in all its forms, EVALUATE, EXIT, nested IF
       IDENTIFICATION DIVISION.
       PROGRAM-ID. CONTROL.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 I               BINARY-LONG.
       01 J               BINARY-LONG.
       01 K               BINARY-LONG VALUE 0.
       01 CHR              PIC X VALUE "b".
       01 GRID.
          05 ROW OCCURS 3.
             10 CELL      BINARY-LONG OCCURS 4.
             10 TAG       PIC X(2).
       PROCEDURE DIVISION.
       MAIN-PARA.
           PERFORM COUNT-UP 3 TIMES
           DISPLAY "k=" K
           PERFORM COUNT-UP UNTIL K >= 6
           DISPLAY "k=" K
           PERFORM WITH TEST AFTER UNTIL K > 0
               DISPLAY "after runs once"
           END-PERFORM
           PERFORM VARYING I FROM 1 BY 1 UNTIL I > 3
               PERFORM VARYING J FROM 1 BY 1 UNTIL J > 4
                   COMPUTE CELL(I, J) = I * 10 + J
               END-PERFORM
               MOVE "r" TO TAG(I)(1:1)
               MOVE I TO K
               MOVE "0" TO TAG(I)(2:1)
           END-PERFORM
           DISPLAY CELL(1, 1) " " CELL(2, 3) " " CELL(3, 4) " " TAG(2)
           MOVE 0 TO K
           PERFORM VARYING I FROM 1 BY 1 UNTIL I > 10
               IF I = 3
                   EXIT PERFORM CYCLE
               END-IF
               IF I = 6
                   EXIT PERFORM
               END-IF
               ADD I TO K
           END-PERFORM
           DISPLAY "k=" K " i=" I
           PERFORM 2 TIMES
               PERFORM CLASSIFY
               MOVE "x" TO CHR
           END-PERFORM
           MOVE "Z" TO CHR
           PERFORM CLASSIFY
           MOVE 5 TO I
           PERFORM EVAL-NUM
           MOVE 42 TO I
           PERFORM EVAL-NUM
           MOVE -3 TO I
           PERFORM EVAL-NUM
           PERFORM EARLY-OUT
           DISPLAY "done"
           STOP RUN.

       COUNT-UP.
           ADD 1 TO K.

       CLASSIFY.
           EVALUATE CHR
               WHEN "a"
               WHEN "b"
                   DISPLAY "ab"
               WHEN "x"
                   DISPLAY "x"
               WHEN OTHER
                   DISPLAY "other " CHR
           END-EVALUATE.

       EVAL-NUM.
           EVALUATE TRUE
               WHEN I < 0
                   DISPLAY "negative"
               WHEN I >= 1 AND I <= 9
                   DISPLAY "digit"
               WHEN OTHER
                   EVALUATE I
                       WHEN 10 THRU 40 DISPLAY "tens"
                       WHEN NOT 99 DISPLAY "not 99"
                   END-EVALUATE
           END-EVALUATE.

       EARLY-OUT.
           IF K > 0
               DISPLAY "leaving"
               EXIT PARAGRAPH
           END-IF
           DISPLAY "not reached".

       FALLS-THROUGH.
           DISPLAY "never".
