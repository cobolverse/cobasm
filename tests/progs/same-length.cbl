       IDENTIFICATION DIVISION.
       PROGRAM-ID. SAMELEN.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 A PIC X(12) VALUE "HELLO WORLD!". 01 B PIC X(12).
       01 C PIC X(40) VALUE ALL "xy". 01 D PIC X(40).
       01 E PIC X VALUE "Q". 01 F PIC X VALUE "R".
       01 T. 05 R OCCURS 3 PIC X(7). 01 I PIC 9 VALUE 2.
       PROCEDURE DIVISION.
           MOVE A TO B. MOVE C TO D. MOVE "SEVEN77" TO R(1) R(2) R(3).
           IF A = B DISPLAY "A=B". IF C = D DISPLAY "C=D".
           MOVE "?" TO B(12:1) D(40:1) R(3)(4:1).
           IF A = B DISPLAY "WRONG". IF C NOT = D DISPLAY "C<>D".
           IF E = F DISPLAY "WRONG". IF E < F DISPLAY "E<F".
           IF R(I) = R(1) DISPLAY "ROW SAME".
           IF R(I) = R(I + 1) DISPLAY "WRONG".
           IF A(1:5) = B(1:5) DISPLAY "PART SAME".
           STOP RUN.
