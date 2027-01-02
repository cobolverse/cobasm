       IDENTIFICATION DIVISION.
       PROGRAM-ID. HOT-LOOP.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 I BINARY-LONG.
       01 V BINARY-LONG.
       01 N BINARY-LONG VALUE 3000000.
       PROCEDURE DIVISION.
           PERFORM VARYING I FROM 1 BY 1 UNTIL I > N
               IF I = 101
                   ADD 11 TO V
                   ADD 17 TO V
               ELSE
                   ADD 1 TO V
               END-IF
               IF I NOT = 202
                   ADD 2 TO V
               ELSE
                   ADD 23 TO V
                   ADD 29 TO V
               END-IF
               IF I = 303
                   ADD 31 TO V
                   ADD 37 TO V
               END-IF
               IF I NOT = 404
                   ADD 3 TO V
               ELSE
                   ADD 41 TO V
                   ADD 43 TO V
               END-IF
           END-PERFORM
           DISPLAY V
           STOP RUN.
