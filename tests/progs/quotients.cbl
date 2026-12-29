       IDENTIFICATION DIVISION.
       PROGRAM-ID. Q.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 A PIC S9(5). 01 B PIC S9(5). 01 C PIC S9(5)V99.
       01 D PIC S9(5).  01 R PIC S9(7)V9(4). 01 R2 PIC S9(7).
       01 E PIC S9(3). 01 I PIC 99. 01 J PIC 99.
       01 K PIC S9(3).
       PROCEDURE DIVISION.
           PERFORM VARYING I FROM 1 BY 1 UNTIL I > 13
             PERFORM VARYING J FROM 1 BY 1 UNTIL J > 13
               COMPUTE A = I * 3 - 20
               COMPUTE B = J * 2 - 13
               COMPUTE K = I - J
               COMPUTE R = A / B * B
               COMPUTE R2 = A / B * B
               DISPLAY A " " B " " R " " R2 WITH NO ADVANCING
               COMPUTE R ROUNDED = A / B * J / 2
               COMPUTE R2 ROUNDED = A / B * B / 2
               DISPLAY " " R " " R2 WITH NO ADVANCING
               COMPUTE R = A / 7 * 21 + K / B
               COMPUTE R2 = I / 7 * (J / 3)
               DISPLAY " " R " " R2 WITH NO ADVANCING
               COMPUTE R = A / B - K / B
               COMPUTE R2 = (A - K) / B
               DISPLAY " " R " " R2 WITH NO ADVANCING
               IF A / B * B = A DISPLAY " E" WITH NO ADVANCING END-IF
               IF A / B * B < A DISPLAY " L" WITH NO ADVANCING END-IF
               IF A / 3 = K / 3 DISPLAY " =" WITH NO ADVANCING END-IF
               IF A / B > K DISPLAY " >" WITH NO ADVANCING END-IF
               DISPLAY " "
             END-PERFORM
           END-PERFORM
           STOP RUN.
