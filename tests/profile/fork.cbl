       IDENTIFICATION DIVISION.
       PROGRAM-ID. PROFILE-FORK.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 PID BINARY-LONG.
       01 I BINARY-LONG.
       01 TOTAL-V BINARY-LONG.
       PROCEDURE DIVISION.
           CALL "fork" RETURNING PID
           PERFORM VARYING I FROM 1 BY 1 UNTIL I > 40
               IF PID = 0
                   ADD 1 TO TOTAL-V
               ELSE
                   ADD 2 TO TOTAL-V
               END-IF
           END-PERFORM
           DISPLAY TOTAL-V
           STOP RUN.
