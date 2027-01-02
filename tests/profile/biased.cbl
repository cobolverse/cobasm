       IDENTIFICATION DIVISION.
       PROGRAM-ID. PROFILE-BRANCHES.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 MODE-X PIC X.
       01 I BINARY-LONG.
       01 N BINARY-LONG.
       01 TOTAL-V BINARY-LONG.
       PROCEDURE DIVISION.
       MAIN-PARA.
           ACCEPT MODE-X FROM ARGUMENT-VALUE
           MOVE 200 TO N
           PERFORM VARYING I FROM 1 BY 1 UNTIL I > N
               IF MODE-X = "A"
                   ADD 1 TO TOTAL-V
                   IF I = 2
                       ADD 10 TO TOTAL-V
                   END-IF
               ELSE
                   ADD 2 TO TOTAL-V
               END-IF
               IF MODE-X = "B"
                   ADD 3 TO TOTAL-V
               END-IF
               PERFORM EARLY-LEAF
           END-PERFORM
           DISPLAY TOTAL-V
           STOP RUN.
       EARLY-LEAF.
           IF MODE-X = "A"
               EXIT PARAGRAPH
           END-IF
           ADD 4 TO TOTAL-V.
