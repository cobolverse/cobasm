      * CALLs of C library functions, which cobasm turns into system
      * calls: the C library's return values must come back unchanged
       IDENTIFICATION DIVISION.
       PROGRAM-ID. SYSCALL.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 K-ONE           BINARY-LONG VALUE 1.
       01 K-BAD           BINARY-LONG VALUE -1.
       01 K-MASK          BINARY-LONG VALUE 128.
       01 MSG             PIC X(6) VALUE "hello" & X"0A".
       01 OK-LINE         PIC X(3) VALUE "ok" & X"0A".
       01 NO-LINE         PIC X(3) VALUE "no" & X"0A".
       01 RC              BINARY-LONG.
       01 LEN             BINARY-LONG VALUE 6.
       01 MASK.
          05 MB           BINARY-CHAR UNSIGNED OCCURS 128.
       PROCEDURE DIVISION.
           CALL "write" USING BY VALUE K-ONE BY REFERENCE MSG
                BY VALUE LEN RETURNING RC
           IF RC = 6 PERFORM SAY-OK ELSE PERFORM SAY-NO END-IF
           CALL "close" USING BY VALUE K-BAD RETURNING RC
           IF RC = -1 PERFORM SAY-OK ELSE PERFORM SAY-NO END-IF
           CALL "getpid" RETURNING RC
           IF RC > 1 PERFORM SAY-OK ELSE PERFORM SAY-NO END-IF
           CALL "sched_getaffinity" USING BY VALUE 0 BY VALUE K-MASK
                BY REFERENCE MASK RETURNING RC
           IF RC = 0 AND MB(1) > 0 AND MB(128) = 0
               PERFORM SAY-OK
           ELSE
               PERFORM SAY-NO
           END-IF
           CALL "write" USING BY VALUE 1 BY REFERENCE MSG(1:2)
                BY VALUE 2 RETURNING RC
           CALL "write" USING BY VALUE 1 BY REFERENCE MSG(6:1)
                BY VALUE 1 RETURNING RC
           STOP RUN.
       SAY-OK.
           CALL "write" USING BY VALUE 1 BY REFERENCE OK-LINE
                BY VALUE 3 RETURNING RC.
       SAY-NO.
           CALL "write" USING BY VALUE 1 BY REFERENCE NO-LINE
                BY VALUE 3 RETURNING RC.
