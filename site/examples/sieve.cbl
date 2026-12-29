       IDENTIFICATION DIVISION.
       PROGRAM-ID. SIEVE.
      * The primes up to 1,000, as Eratosthenes found them. A flag
      * that has been struck out is an X.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 FLAGS                   VALUE ALL ".".
          05 FLAG                 PIC X OCCURS 1000.
       01 N                       PIC 9(4) COMP-5.
       01 M                       PIC 9(4) COMP-5.
       01 HOW-MANY                PIC 9(4) VALUE 0.
       PROCEDURE DIVISION.
       MAIN-LINE.
           MOVE "X" TO FLAG(1)
           PERFORM VARYING N FROM 2 BY 1 UNTIL N * N > 1000
               IF FLAG(N) = "."
                   COMPUTE M = N * N
                   PERFORM STRIKE-OUT UNTIL M > 1000
               END-IF
           END-PERFORM
           PERFORM VARYING N FROM 1 BY 1 UNTIL N > 1000
               IF FLAG(N) = "."
                   ADD 1 TO HOW-MANY
               END-IF
           END-PERFORM
           DISPLAY "There are " HOW-MANY " primes up to 1,000."
           STOP RUN.

       STRIKE-OUT.
           MOVE "X" TO FLAG(M)
           ADD N TO M.
