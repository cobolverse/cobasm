      * scans that cobasm runs 16 bytes at a time: PERFORM UNTIL
      * X(V:1) = c OR ... ADD 1 TO V, with and without a limit
       IDENTIFICATION DIVISION.
       PROGRAM-ID. SCAN.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 BUF             PIC X(100).
       01 SP-CHAR         PIC X VALUE SPACE.
       01 LF-CHAR         PIC X VALUE X"0A".
       01 V               BINARY-LONG.
       01 LIM             BINARY-LONG.
       01 S               BINARY-LONG.
       PROCEDURE DIVISION.
           MOVE ALL "a" TO BUF
           MOVE "," TO BUF(3:1)
           MOVE ";" TO BUF(40:1)
           MOVE LF-CHAR TO BUF(77:1)
           MOVE LF-CHAR TO BUF(100:1)
           PERFORM VARYING S FROM 1 BY 1 UNTIL S > 100
               MOVE S TO V
               PERFORM UNTIL BUF(V:1) = LF-CHAR
                   ADD 1 TO V
               END-PERFORM
               DISPLAY "lf " S " " V
           END-PERFORM
           PERFORM VARYING S FROM 1 BY 7 UNTIL S > 100
               MOVE S TO V
               PERFORM UNTIL BUF(V:1) = "," OR BUF(V:1) = ";"
                       OR BUF(V:1) = SPACE OR BUF(V:1) = LF-CHAR
                   ADD 1 TO V
               END-PERFORM
               DISPLAY "any " S " " V
           END-PERFORM
           PERFORM VARYING LIM FROM 0 BY 9 UNTIL LIM > 60
               PERFORM VARYING S FROM 1 BY 11 UNTIL S > 70
                   MOVE S TO V
                   PERFORM UNTIL V > LIM OR BUF(V:1) = ";"
                           OR BUF(V:1) = ","
                       ADD 1 TO V
                   END-PERFORM
                   DISPLAY "lim " LIM " " S " " V
               END-PERFORM
           END-PERFORM
           MOVE 40 TO LIM
           MOVE 40 TO V
           PERFORM UNTIL V > LIM OR BUF(V:1) = ";"
               ADD 1 TO V
           END-PERFORM
           DISPLAY "at limit " V
           MOVE 39 TO LIM
           MOVE 1 TO V
           PERFORM UNTIL V > LIM OR BUF(V:1) = ";"
               ADD 1 TO V
           END-PERFORM
           DISPLAY "before " V
           STOP RUN.
